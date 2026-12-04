from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from typing import Any, Literal, cast, overload

import httpx
from packaging.version import InvalidVersion, Version

from software.logging.log_utils import log_suppressed_exception
from software.network.http.client_policy import (
    CLIENT_LIMITS as _CLIENT_LIMITS,
)
from software.network.http.client_policy import (
    CLIENT_TTL_SECONDS as _CLIENT_TTL,
)
from software.network.http.client_policy import (
    MAX_CLIENTS as _MAX_CLIENTS,
)
from software.network.http.client_policy import (
    BaseClientPool,
    BaseStreamResponse,
)
from software.network.http.client_policy import (
    ClientEntry as _ClientEntry,
)
from software.network.http.client_policy import (
    ClientKey as _ClientKey,
)
from software.network.http.client_policy import (
    normalize_timeout as _normalize_timeout,
)
from software.network.http.client_policy import (
    resolve_proxy as _resolve_proxy,
)
from software.network.http.client_policy import (
    resolve_ssl_verify as _resolve_ssl_verify,
)

_MIN_HTTPX_VERSION = Version("0.27.0")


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
            f"当前 httpx 版本过旧：{current_version}。本项目需要 httpx>={_MIN_HTTPX_VERSION},<1。"
            "请在项目根目录执行：uv sync"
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


class _StreamResponse(BaseStreamResponse):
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


class _SyncClientManager(BaseClientPool[_ClientKey, httpx.Client]):
    def _create_client(
        self,
        *,
        proxy: str | None,
        verify: bool | str,
        follow_redirects: bool,
        trust_env: bool,
    ) -> httpx.Client:
        return httpx.Client(
            timeout=None,
            verify=_resolve_ssl_verify(verify),
            proxy=proxy,
            follow_redirects=follow_redirects,
            trust_env=trust_env,
            limits=_CLIENT_LIMITS,
        )

    def _close_clients(self, clients: list[httpx.Client]) -> None:
        for client in clients:
            try:
                client.close()
            except Exception as exc:
                log_suppressed_exception(
                    "_SyncClientManager._close_clients client.close()", exc, level=logging.WARNING
                )

    def acquire(
        self,
        *,
        proxy: str | None,
        verify: bool | str,
        follow_redirects: bool,
        trust_env: bool,
    ) -> tuple[_ClientKey, _ClientEntry[httpx.Client]]:
        key = _ClientKey(
            proxy=proxy,
            verify=verify,
            follow_redirects=follow_redirects,
            trust_env=trust_env,
        )
        entry, clients_to_close = self._acquire_entry(
            key,
            lambda: self._create_client(
                proxy=proxy,
                verify=verify,
                follow_redirects=follow_redirects,
                trust_env=trust_env,
            ),
            max_clients=_MAX_CLIENTS,
            ttl_seconds=_CLIENT_TTL,
        )
        self._close_clients(clients_to_close)
        return key, entry

    def release(self, key: _ClientKey) -> None:
        self._release_entry(key)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Any = None,
        content: Any = None,
        data: Any = None,
        headers: Any = None,
        cookies: Any = None,
        files: Any = None,
        auth: Any = None,
        timeout: Any = None,
        allow_redirects: bool = True,
        proxies: Any = None,
        stream: bool = False,
        verify: bool | str = True,
        json: Any = None,
    ) -> httpx.Response | _StreamResponse:
        proxy, trust_env = _resolve_proxy(proxies, url)
        key, entry = self.acquire(
            proxy=proxy,
            verify=verify,
            follow_redirects=allow_redirects,
            trust_env=trust_env,
        )
        req_kwargs: dict[str, Any] = {
            "method": method,
            "url": url,
            "params": params,
            "content": content,
            "data": data,
            "headers": headers,
            "cookies": cookies,
            "files": files,
            "auth": auth,
            "json": json,
            "timeout": _normalize_timeout(timeout),
        }
        try:
            if stream:
                stream_ctx = entry.client.stream(**req_kwargs)
                response = stream_ctx.__enter__()
                return _StreamResponse(response, stream_ctx, lambda: self.release(key))
            response = entry.client.request(**req_kwargs)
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
        temp_client: httpx.Client | None = None
        try:
            temp_client = httpx.Client(
                timeout=None, limits=_CLIENT_LIMITS, verify=False, trust_env=False
            )
            _PREWARMED = True
        except Exception as exc:
            log_suppressed_exception(
                "http_client.prewarm httpx.Client()", exc, level=logging.WARNING
            )
        finally:
            if temp_client is not None:
                try:
                    temp_client.close()
                except Exception as exc:
                    log_suppressed_exception(
                        "http_client.prewarm temp_client.close()", exc, level=logging.WARNING
                    )


def close() -> None:
    try:
        _client_manager.close()
    except Exception as exc:
        log_suppressed_exception(
            "http_client.close _client_manager.close()", exc, level=logging.WARNING
        )


@overload
def request(method: str, url: str, *, stream: Literal[True], **kwargs: Any) -> _StreamResponse: ...


@overload
def request(
    method: str, url: str, *, stream: Literal[False] = False, **kwargs: Any
) -> httpx.Response: ...


def request(method: str, url: str, **kwargs: Any) -> httpx.Response | _StreamResponse:
    return _client_manager.request(method, url, **kwargs)


@overload
def get(url: str, *, stream: Literal[True], **kwargs: Any) -> _StreamResponse: ...


@overload
def get(url: str, *, stream: Literal[False] = False, **kwargs: Any) -> httpx.Response: ...


def get(url: str, **kwargs: Any) -> httpx.Response | _StreamResponse:
    return cast(httpx.Response | _StreamResponse, request("GET", url, **kwargs))


@overload
def post(url: str, *, stream: Literal[True], **kwargs: Any) -> _StreamResponse: ...


@overload
def post(url: str, *, stream: Literal[False] = False, **kwargs: Any) -> httpx.Response: ...


def post(url: str, **kwargs: Any) -> httpx.Response | _StreamResponse:
    return cast(httpx.Response | _StreamResponse, request("POST", url, **kwargs))
