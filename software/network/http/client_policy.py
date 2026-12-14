from __future__ import annotations

import ssl
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TypedDict, overload
from urllib.parse import urlsplit

import httpx

CLIENT_LIMITS = httpx.Limits(max_connections=100, max_keepalive_connections=64)
MAX_CLIENTS = 128
CLIENT_TTL_SECONDS = 300
_STALE_CLEANUP_INTERVAL_SECONDS = 15.0

_DEFAULT_SSL_CONTEXT_LOCK = threading.Lock()
_DEFAULT_SSL_CONTEXT: ssl.SSLContext | None = None


def resolve_ssl_verify(verify: bool | str | ssl.SSLContext) -> bool | str | ssl.SSLContext:
    global _DEFAULT_SSL_CONTEXT
    if verify is not True:
        return verify
    if _DEFAULT_SSL_CONTEXT is not None:
        return _DEFAULT_SSL_CONTEXT
    with _DEFAULT_SSL_CONTEXT_LOCK:
        if _DEFAULT_SSL_CONTEXT is None:
            _DEFAULT_SSL_CONTEXT = ssl.create_default_context()
        return _DEFAULT_SSL_CONTEXT


class ClientOptions(TypedDict):
    proxy: str | None
    verify: bool | str
    follow_redirects: bool
    trust_env: bool


class HttpxOptions(TypedDict):
    proxy: str | None
    verify: bool | str | ssl.SSLContext
    follow_redirects: bool
    trust_env: bool
    timeout: None
    limits: httpx.Limits


type Timeout = float | httpx.Timeout | None
type TimeoutPair = tuple[float | None, float | None]
type TimeoutInput = Timeout | TimeoutPair | tuple[*TimeoutPair, *TimeoutPair]
type Proxies = str | dict[str, str] | None


class TransportOptions(TypedDict, total=False):
    headers: Mapping[str, str] | None
    params: Mapping[str, str | float | None] | None
    data: Mapping[str, object] | None
    json: object
    content: str | bytes | None
    cookies: dict[str, str] | httpx.Cookies | None
    extensions: dict[str, object] | None


class TimedOptions(TransportOptions, total=False):
    timeout: TimeoutInput


class RequestOptions(TimedOptions, total=False):
    allow_redirects: bool
    verify: bool | str
    proxies: Proxies


class StreamOptions(RequestOptions, total=False):
    stream: bool


def build_httpx_client_kwargs(
    *, proxy: str | None, verify: bool | str, follow_redirects: bool, trust_env: bool
) -> HttpxOptions:
    return {
        "timeout": None,
        "verify": resolve_ssl_verify(verify),
        "proxy": proxy,
        "follow_redirects": follow_redirects,
        "trust_env": trust_env,
        "limits": CLIENT_LIMITS,
    }


@dataclass(frozen=True)
class ClientKey:
    proxy: str | None
    verify: bool | str
    follow_redirects: bool
    trust_env: bool


@dataclass
class ClientEntry[ClientT]:
    client: ClientT
    last_used: float
    active_requests: int = 0


class BaseStreamResponse[Context, Result]:
    def __init__(
        self, response: httpx.Response, stream_ctx: Context, release: Callable[[], Result]
    ) -> None:
        self._response = response
        self._stream_ctx = stream_ctx
        self._release = release
        self._closed = False

    @property
    def status_code(self) -> int:
        return self._response.status_code

    @property
    def headers(self) -> httpx.Headers:
        return self._response.headers

    @property
    def text(self) -> str:
        return self._response.text

    @property
    def content(self) -> bytes:
        return self._response.content

    def json(self) -> object:
        return self._response.json()

    def raise_for_status(self) -> None:
        self._response.raise_for_status()


class BaseClientPool[KeyT, ClientT]:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._clients: OrderedDict[KeyT, ClientEntry[ClientT]] = OrderedDict()
        self._last_cleanup_at: float = 0.0

    def _should_cleanup_stale(self, now: float, ttl_seconds: float) -> bool:
        return (now - self._last_cleanup_at) >= min(_STALE_CLEANUP_INTERVAL_SECONDS, ttl_seconds)

    def _select_stale_clients_locked(
        self, ttl_seconds: float = CLIENT_TTL_SECONDS, *, now: float | None = None
    ) -> list[ClientT]:
        current = time.monotonic() if now is None else now
        stale_keys = [
            key
            for key, entry in self._clients.items()
            if entry.active_requests <= 0 and (current - entry.last_used) > ttl_seconds
        ]
        stale = [
            entry.client
            for key in stale_keys
            if (entry := self._clients.pop(key, None)) is not None
        ]
        self._last_cleanup_at = current
        return stale

    def _evict_oldest_idle_client_locked(self) -> ClientT | None:
        for key, entry in self._clients.items():
            if entry.active_requests <= 0:
                self._clients.pop(key, None)
                return entry.client
        return None

    def _acquire_entry(
        self,
        storage_key: KeyT,
        factory: Callable[[], ClientT],
        *,
        max_clients: int = MAX_CLIENTS,
        ttl_seconds: float = CLIENT_TTL_SECONDS,
    ) -> tuple[ClientEntry[ClientT], list[ClientT]]:
        now = time.monotonic()
        clients_to_close: list[ClientT] = []
        with self._lock:
            entry = self._clients.get(storage_key)
            if entry is not None:
                entry.last_used = now
                entry.active_requests += 1
                self._clients.move_to_end(storage_key)
                if self._should_cleanup_stale(now, ttl_seconds):
                    clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds, now=now))
                return entry, clients_to_close
            if len(self._clients) >= max_clients:
                clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds, now=now))
                if (
                    len(self._clients) >= max_clients
                    and (evicted := self._evict_oldest_idle_client_locked()) is not None
                ):
                    clients_to_close.append(evicted)
            elif self._should_cleanup_stale(now, ttl_seconds):
                clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds, now=now))
            entry = ClientEntry(client=factory(), last_used=now, active_requests=1)
            self._clients[storage_key] = entry
        return entry, clients_to_close

    def _release_entry(
        self,
        storage_key: KeyT,
        *,
        cleanup_stale: bool = False,
        ttl_seconds: float = CLIENT_TTL_SECONDS,
    ) -> list[ClientT]:
        now = time.monotonic()
        with self._lock:
            entry = self._clients.get(storage_key)
            if entry is None:
                return []
            entry.active_requests = max(0, entry.active_requests - 1)
            entry.last_used = now
            self._clients.move_to_end(storage_key)
            if cleanup_stale and self._should_cleanup_stale(now, ttl_seconds):
                return self._select_stale_clients_locked(ttl_seconds, now=now)
        return []


def resolve_proxy(proxies: Proxies, url: str) -> tuple[str | None, bool]:
    if proxies is None:
        return None, True
    if proxies == {}:
        return None, False
    if isinstance(proxies, str):
        return proxies, False
    if isinstance(proxies, dict):
        http_proxy = proxies.get("http") or proxies.get("http://")
        https_proxy = proxies.get("https") or proxies.get("https://")
        if not http_proxy and not https_proxy:
            return None, False
        chosen = (
            (https_proxy or http_proxy)
            if urlsplit(url).scheme.lower() == "https"
            else (http_proxy or https_proxy)
        )
        return str(chosen), False
    return None, False


def split_timeout(options: TimedOptions) -> tuple[Timeout, TransportOptions]:
    return normalize_timeout(options.pop("timeout", None)), options


@overload
def normalize_timeout(
    timeout: TimeoutPair | tuple[*TimeoutPair, *TimeoutPair],
) -> httpx.Timeout: ...
@overload
def normalize_timeout(timeout: Timeout) -> Timeout: ...
def normalize_timeout(timeout: TimeoutInput) -> Timeout:
    if timeout is None or isinstance(timeout, float):
        return timeout
    if isinstance(timeout, int):
        return float(timeout)
    if isinstance(timeout, tuple):
        vals = [float(v) if v is not None else None for v in timeout]
        if len(vals) == 2:
            return httpx.Timeout(connect=vals[0], read=vals[1], write=vals[1], pool=vals[0])
        return httpx.Timeout(connect=vals[0], read=vals[1], write=vals[2], pool=vals[3])
    return timeout


__all__ = [
    "CLIENT_LIMITS",
    "CLIENT_TTL_SECONDS",
    "MAX_CLIENTS",
    "BaseClientPool",
    "BaseStreamResponse",
    "ClientEntry",
    "ClientKey",
    "build_httpx_client_kwargs",
    "normalize_timeout",
    "resolve_proxy",
    "resolve_ssl_verify",
]
