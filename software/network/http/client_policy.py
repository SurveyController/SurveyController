from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, Optional, Tuple, TypeVar
from urllib.parse import urlsplit

import httpx

CLIENT_LIMITS = httpx.Limits(max_connections=20, max_keepalive_connections=10)
MAX_CLIENTS = 20
CLIENT_TTL_SECONDS = 300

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
        self._clients: dict[KeyT, ClientEntry[ClientT]] = {}

    def _select_stale_clients_locked(
        self, ttl_seconds: float = CLIENT_TTL_SECONDS
    ) -> list[ClientT]:
        now = time.time()
        stale_keys = [
            key
            for key, entry in self._clients.items()
            if entry.active_requests <= 0 and (now - entry.last_used) > ttl_seconds
        ]
        stale: list[ClientT] = []
        for key in stale_keys:
            entry = self._clients.pop(key, None)
            if entry is not None:
                stale.append(entry.client)
        return stale

    def _evict_oldest_idle_client_locked(self) -> ClientT | None:
        idle_items = [
            (key, entry) for key, entry in self._clients.items() if entry.active_requests <= 0
        ]
        if not idle_items:
            return None
        oldest_key, oldest_entry = min(idle_items, key=lambda item: item[1].last_used)
        self._clients.pop(oldest_key, None)
        return oldest_entry.client

    def _acquire_entry(
        self,
        storage_key: KeyT,
        factory: Callable[[], ClientT],
        *,
        max_clients: int = MAX_CLIENTS,
        ttl_seconds: float = CLIENT_TTL_SECONDS,
    ) -> tuple[ClientEntry[ClientT], list[ClientT]]:
        now = time.time()
        clients_to_close: list[ClientT] = []
        with self._lock:
            clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds))
            entry = self._clients.get(storage_key)
            if entry is None:
                if len(self._clients) >= max_clients:
                    evicted = self._evict_oldest_idle_client_locked()
                    if evicted is not None:
                        clients_to_close.append(evicted)
                entry = ClientEntry(client=factory(), last_used=now)
                self._clients[storage_key] = entry
            entry.last_used = now
            entry.active_requests += 1
        return entry, clients_to_close

    def _release_entry(
        self,
        storage_key: KeyT,
        *,
        cleanup_stale: bool = False,
        ttl_seconds: float = CLIENT_TTL_SECONDS,
    ) -> list[ClientT]:
        clients_to_close: list[ClientT] = []
        with self._lock:
            entry = self._clients.get(storage_key)
            if entry is None:
                return clients_to_close
            entry.active_requests = max(0, entry.active_requests - 1)
            entry.last_used = time.time()
            if cleanup_stale:
                clients_to_close.extend(self._select_stale_clients_locked(ttl_seconds))
        return clients_to_close


def resolve_proxy(proxies: Any, url: str) -> Tuple[Optional[str], bool]:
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
    "BaseClientPool",
    "BaseStreamResponse",
    "CLIENT_LIMITS",
    "CLIENT_TTL_SECONDS",
    "ClientEntry",
    "ClientKey",
    "MAX_CLIENTS",
    "normalize_timeout",
    "resolve_proxy",
]
