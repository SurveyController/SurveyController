from __future__ import annotations

import ssl
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar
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
    ctx = _DEFAULT_SSL_CONTEXT
    if ctx is not None:
        return ctx
    with _DEFAULT_SSL_CONTEXT_LOCK:
        if _DEFAULT_SSL_CONTEXT is None:
            _DEFAULT_SSL_CONTEXT = ssl.create_default_context()
        return _DEFAULT_SSL_CONTEXT


KeyT = TypeVar("KeyT")
ClientT = TypeVar("ClientT")


@dataclass(frozen=True)
class ClientKey:
    proxy: str | None
    verify: bool | str
    follow_redirects: bool
    trust_env: bool


@dataclass
class ClientEntry(Generic[ClientT]):
    client: ClientT
    last_used: float
    active_requests: int = 0


class BaseStreamResponse:
    def __init__(self, response: httpx.Response, stream_ctx: Any, release: Any) -> None:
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

    def json(self) -> Any:
        return self._response.json()

    def raise_for_status(self) -> None:
        self._response.raise_for_status()


class BaseClientPool(Generic[KeyT, ClientT]):
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._clients: OrderedDict[KeyT, ClientEntry[ClientT]] = OrderedDict()
        self._last_cleanup_at: float = 0.0

    def _select_stale_clients_locked(
        self, ttl_seconds: float = CLIENT_TTL_SECONDS, *, now: float | None = None
    ) -> list[ClientT]:
        current = time.monotonic() if now is None else now
        stale_keys = [
            key
            for key, entry in self._clients.items()
            if entry.active_requests <= 0 and (current - entry.last_used) > ttl_seconds
        ]
        stale: list[ClientT] = []
        for key in stale_keys:
            entry = self._clients.pop(key, None)
            if entry is not None:
                stale.append(entry.client)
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
                if (now - self._last_cleanup_at) >= min(
                    _STALE_CLEANUP_INTERVAL_SECONDS, ttl_seconds
                ):
                    clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds, now=now))
                return entry, clients_to_close
            if len(self._clients) >= max_clients:
                clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds, now=now))
                if len(self._clients) >= max_clients:
                    evicted = self._evict_oldest_idle_client_locked()
                    if evicted is not None:
                        clients_to_close.append(evicted)
            elif (now - self._last_cleanup_at) >= min(_STALE_CLEANUP_INTERVAL_SECONDS, ttl_seconds):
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
        clients_to_close: list[ClientT] = []
        now = time.monotonic()
        with self._lock:
            entry = self._clients.get(storage_key)
            if entry is None:
                return clients_to_close
            entry.active_requests = max(0, entry.active_requests - 1)
            entry.last_used = now
            self._clients.move_to_end(storage_key)
            if cleanup_stale and (now - self._last_cleanup_at) >= min(
                _STALE_CLEANUP_INTERVAL_SECONDS, ttl_seconds
            ):
                clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds, now=now))
        return clients_to_close


def resolve_proxy(proxies: Any, url: str) -> tuple[str | None, bool]:
    if proxies is None:
        return None, True
    if proxies == {}:
        return None, False
    if isinstance(proxies, str):
        return proxies, False
    if isinstance(proxies, dict):
        scheme = urlsplit(url).scheme.lower()
        http_proxy = proxies.get("http") or proxies.get("http://")
        https_proxy = proxies.get("https") or proxies.get("https://")
        if not http_proxy and not https_proxy:
            return None, False
        if scheme == "https":
            return str(https_proxy or http_proxy), False
        return str(http_proxy or https_proxy), False
    return None, False


def normalize_timeout(timeout: Any) -> Any:
    if timeout is None:
        return None
    if isinstance(timeout, (int, float)):
        return float(timeout)
    if isinstance(timeout, tuple):
        if len(timeout) == 2:
            connect, read = timeout
            connect_val = float(connect) if connect is not None else None
            read_val = float(read) if read is not None else None
            return httpx.Timeout(
                connect=connect_val, read=read_val, write=read_val, pool=connect_val
            )
        if len(timeout) == 4:
            connect, read, write, pool = timeout
            return httpx.Timeout(
                connect=float(connect) if connect is not None else None,
                read=float(read) if read is not None else None,
                write=float(write) if write is not None else None,
                pool=float(pool) if pool is not None else None,
            )
    return timeout


__all__ = [
    "CLIENT_LIMITS",
    "CLIENT_TTL_SECONDS",
    "MAX_CLIENTS",
    "BaseClientPool",
    "BaseStreamResponse",
    "ClientEntry",
    "ClientKey",
    "normalize_timeout",
    "resolve_proxy",
    "resolve_ssl_verify",
]
