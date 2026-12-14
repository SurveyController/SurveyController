from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import AbstractContextManager
from typing import Literal, Unpack, overload

import httpx
from packaging.version import InvalidVersion, Version

from software.logging.log_utils import log_suppressed_exception
from software.network.http.client_policy import (
    CLIENT_LIMITS,
    CLIENT_TTL_SECONDS,
    MAX_CLIENTS,
    BaseClientPool,
    BaseStreamResponse,
    ClientEntry,
    ClientKey,
    ClientOptions,
    Proxies,
    RequestOptions,
    StreamOptions,
    TimedOptions,
    build_httpx_client_kwargs,
    normalize_timeout,
    resolve_proxy,
    split_timeout,
)

_MIN_HTTPX_VERSION = Version("0.27.0")
_MAX_CLIENTS = MAX_CLIENTS
_CLIENT_TTL = CLIENT_TTL_SECONDS
_CLIENT_LIMITS = CLIENT_LIMITS
_resolve_proxy = resolve_proxy
_normalize_timeout = normalize_timeout


def _ensure_supported_httpx() -> None:
    raw_version = getattr(httpx, "__version__", "")
    try:
        current_version = Version(raw_version)
    except InvalidVersion as exc:
        raise RuntimeError(
            f"检测到无法识别的 httpx 版本：{raw_version!r}。请在项目根目录执行 uv sync，重新装回锁定依赖。"
        ) from exc
    if current_version < _MIN_HTTPX_VERSION:
        raise RuntimeError(
            f"当前 httpx 版本过旧：{current_version}。本项目需要 httpx>={_MIN_HTTPX_VERSION},<1。请在项目根目录执行：uv sync"
        )


_ensure_supported_httpx()

_PREWARM_LOCK = threading.Lock()
_PREWARMED = False

RequestException = httpx.HTTPError
TransportError = httpx.TransportError
Timeout = httpx.TimeoutException
ConnectTimeout = httpx.ConnectTimeout
ReadTimeout = httpx.ReadTimeout
ConnectionError = httpx.ConnectError
ProxyError = httpx.ProxyError
RemoteProtocolError = httpx.RemoteProtocolError
HTTPError = httpx.HTTPStatusError


class _StreamResponse(BaseStreamResponse[AbstractContextManager[httpx.Response], None]):
    def iter_content(self, chunk_size: int = 8192) -> Iterator[bytes]:
        try:
            for chunk in self._response.iter_bytes(chunk_size=max(int(chunk_size), 1)):
                if chunk:
                    yield chunk
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stream_ctx.__exit__(None, None, None)
        except Exception as exc:
            log_suppressed_exception(
                "_StreamResponse.close stream_ctx.__exit__", exc, level=logging.WARNING
            )
        finally:
            try:
                self._release()
            except Exception as exc:
                log_suppressed_exception(
                    "_StreamResponse.close release()", exc, level=logging.WARNING
                )

    def __del__(self) -> None:
        self.close()


class _SyncClientManager(BaseClientPool[ClientKey, httpx.Client]):
    def _create_client(self, **kwargs: Unpack[ClientOptions]) -> httpx.Client:
        return httpx.Client(**build_httpx_client_kwargs(**kwargs))

    def _close_clients(self, clients: list[httpx.Client]) -> None:
        for client in clients:
            try:
                client.close()
            except Exception as exc:
                log_suppressed_exception(
                    "_SyncClientManager._close_clients client.close()", exc, level=logging.WARNING
                )

    def acquire(
        self, *, proxy: str | None, verify: bool | str, follow_redirects: bool, trust_env: bool
    ) -> tuple[ClientKey, ClientEntry[httpx.Client]]:
        key = ClientKey(
            proxy=proxy, verify=verify, follow_redirects=follow_redirects, trust_env=trust_env
        )
        entry, clients_to_close = self._acquire_entry(
            key,
            lambda: self._create_client(
                proxy=proxy, verify=verify, follow_redirects=follow_redirects, trust_env=trust_env
            ),
            max_clients=_MAX_CLIENTS,
            ttl_seconds=_CLIENT_TTL,
        )
        self._close_clients(clients_to_close)
        return key, entry

    def release(self, key: ClientKey) -> None:
        self._release_entry(key)

    def request(
        self,
        method: str,
        url: str,
        *,
        stream: bool = False,
        allow_redirects: bool = True,
        verify: bool | str = True,
        proxies: Proxies = None,
        **kwargs: Unpack[TimedOptions],
    ) -> httpx.Response | _StreamResponse:
        proxy, trust_env = resolve_proxy(proxies, url)
        timeout, transport = split_timeout(kwargs)
        key, entry = self.acquire(
            proxy=proxy, verify=verify, follow_redirects=allow_redirects, trust_env=trust_env
        )
        try:
            if stream:
                stream_ctx = entry.client.stream(method, url, timeout=timeout, **transport)
                return _StreamResponse(
                    stream_ctx.__enter__(), stream_ctx, lambda: self.release(key)
                )
            response = entry.client.request(method, url, timeout=timeout, **transport)
            self.release(key)
            return response
        except Exception:
            self.release(key)
            raise

    def close(self) -> None:
        with self._lock:
            clients = [entry.client for entry in self._clients.values()]
            self._clients.clear()
        self._close_clients(clients)


_client_manager = _SyncClientManager()


def prewarm() -> None:
    global _PREWARMED
    if _PREWARMED:
        return
    with _PREWARM_LOCK:
        if _PREWARMED:
            return
        try:
            with httpx.Client(timeout=None, limits=_CLIENT_LIMITS, verify=False, trust_env=False):
                _PREWARMED = True
        except Exception as exc:
            log_suppressed_exception(
                "http_client.prewarm httpx.Client()", exc, level=logging.WARNING
            )


def close() -> None:
    try:
        _client_manager.close()
    except Exception as exc:
        log_suppressed_exception(
            "http_client.close _client_manager.close()", exc, level=logging.WARNING
        )


@overload
def request(
    method: str, url: str, *, stream: Literal[True], **kwargs: Unpack[RequestOptions]
) -> _StreamResponse: ...
@overload
def request(
    method: str, url: str, *, stream: Literal[False] = False, **kwargs: Unpack[RequestOptions]
) -> httpx.Response: ...
@overload
def request(
    method: str, url: str, *, stream: bool, **kwargs: Unpack[RequestOptions]
) -> httpx.Response | _StreamResponse: ...
def request(
    method: str, url: str, **kwargs: Unpack[StreamOptions]
) -> httpx.Response | _StreamResponse:
    return _client_manager.request(method, url, **kwargs)


@overload
def get(
    url: str, *, stream: Literal[True], **kwargs: Unpack[RequestOptions]
) -> _StreamResponse: ...
@overload
def get(
    url: str, *, stream: Literal[False] = False, **kwargs: Unpack[RequestOptions]
) -> httpx.Response: ...
def get(url: str, **kwargs: Unpack[StreamOptions]) -> httpx.Response | _StreamResponse:
    return request("GET", url, **kwargs)


@overload
def post(
    url: str, *, stream: Literal[True], **kwargs: Unpack[RequestOptions]
) -> _StreamResponse: ...
@overload
def post(
    url: str, *, stream: Literal[False] = False, **kwargs: Unpack[RequestOptions]
) -> httpx.Response: ...
def post(url: str, **kwargs: Unpack[StreamOptions]) -> httpx.Response | _StreamResponse:
    return request("POST", url, **kwargs)
