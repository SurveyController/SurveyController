from __future__ import annotations

import asyncio
import contextvars
import logging
from contextlib import asynccontextmanager
from typing import Any, Literal, cast, overload

import httpx

from software.logging.log_utils import log_suppressed_exception
from software.network.http.client_policy import (
    CLIENT_LIMITS,
    CLIENT_TTL_SECONDS,
    MAX_CLIENTS,
    BaseClientPool,
    BaseStreamResponse,
    normalize_timeout,
    resolve_proxy,
    resolve_ssl_verify,
)
from software.network.http.client_policy import (
    ClientEntry as _AsyncClientEntry,
)
from software.network.http.client_policy import (
    ClientKey as _AsyncClientKey,
)

_MAX_CLIENTS = MAX_CLIENTS
_CLIENT_TTL = CLIENT_TTL_SECONDS


class _AsyncStreamResponse(BaseStreamResponse):
    async def aiter_content(self, chunk_size: int = 8192):
        try:
            async for chunk in self._response.aiter_bytes(chunk_size=max(int(chunk_size), 1)):
                if chunk:
                    yield chunk
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self._stream_ctx.__aexit__(None, None, None)
        finally:
            try:
                await self._release()
            except Exception as exc:
                log_suppressed_exception(
                    "_AsyncStreamResponse.aclose release()", exc, level=logging.WARNING
                )


class _AsyncClientManager(BaseClientPool[tuple[int, _AsyncClientKey], httpx.AsyncClient]):
    def _make_storage_key(
        self, loop: asyncio.AbstractEventLoop, key: _AsyncClientKey
    ) -> tuple[int, _AsyncClientKey]:
        return id(loop), key

    def _create_client(
        self,
        *,
        proxy: str | None,
        verify: bool | str,
        follow_redirects: bool,
        trust_env: bool,
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=None,
            verify=resolve_ssl_verify(verify),
            proxy=proxy,
            follow_redirects=follow_redirects,
            trust_env=trust_env,
            limits=CLIENT_LIMITS,
        )

    async def _close_clients(self, clients: list[httpx.AsyncClient]) -> None:
        for client in clients:
            try:
                await client.aclose()
            except Exception as exc:
                log_suppressed_exception(
                    "_AsyncClientManager._close_clients client.aclose()", exc, level=logging.WARNING
                )

    def acquire(
        self,
        *,
        loop: asyncio.AbstractEventLoop,
        proxy: str | None,
        verify: bool | str,
        follow_redirects: bool,
        trust_env: bool,
    ) -> tuple[
        tuple[int, _AsyncClientKey], _AsyncClientEntry[httpx.AsyncClient], list[httpx.AsyncClient]
    ]:
        key = _AsyncClientKey(
            proxy=proxy,
            verify=verify,
            follow_redirects=follow_redirects,
            trust_env=trust_env,
        )
        storage_key = self._make_storage_key(loop, key)
        entry, clients_to_close = self._acquire_entry(
            storage_key,
            lambda: self._create_client(
                proxy=proxy,
                verify=verify,
                follow_redirects=follow_redirects,
                trust_env=trust_env,
            ),
            max_clients=_MAX_CLIENTS,
            ttl_seconds=_CLIENT_TTL,
        )
        return storage_key, entry, clients_to_close

    async def release(self, storage_key: tuple[int, _AsyncClientKey]) -> None:
        clients_to_close = self._release_entry(
            storage_key, cleanup_stale=True, ttl_seconds=_CLIENT_TTL
        )
        if clients_to_close:
            await self._close_clients(clients_to_close)

    async def request(
        self, method: str, url: str, **kwargs: Any
    ) -> httpx.Response | _AsyncStreamResponse:
        stream = bool(kwargs.pop("stream", False))
        allow_redirects = bool(kwargs.pop("allow_redirects", True))
        verify = kwargs.pop("verify", True)
        proxies = kwargs.pop("proxies", None)
        proxy, trust_env = resolve_proxy(proxies, url)
        timeout = normalize_timeout(kwargs.pop("timeout", None))
        loop = asyncio.get_running_loop()
        storage_key, entry, clients_to_close = self.acquire(
            loop=loop,
            proxy=proxy,
            verify=verify,
            follow_redirects=allow_redirects,
            trust_env=trust_env,
        )
        if clients_to_close:
            await self._close_clients(clients_to_close)
        if stream:
            stream_ctx = entry.client.stream(method, url, timeout=timeout, **kwargs)
            try:
                response = await stream_ctx.__aenter__()
            except BaseException:
                await self.release(storage_key)
                raise
            return _AsyncStreamResponse(response, stream_ctx, lambda: self.release(storage_key))
        try:
            return await entry.client.request(method, url, timeout=timeout, **kwargs)
        finally:
            await self.release(storage_key)

    async def close_for_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        loop_id = id(loop)
        with self._lock:
            storage_keys = [key for key in self._clients if key[0] == loop_id]
            clients = [self._clients.pop(key).client for key in storage_keys]
        await self._close_clients(clients)


_client_manager = _AsyncClientManager()
_scoped_client_manager: contextvars.ContextVar[_AsyncClientManager | None] = contextvars.ContextVar(
    "surveycontroller_async_client_manager",
    default=None,
)


def _current_client_manager() -> _AsyncClientManager:
    return _scoped_client_manager.get() or _client_manager


@asynccontextmanager
async def async_client_scope():
    manager = _AsyncClientManager()
    token = _scoped_client_manager.set(manager)
    try:
        yield
    finally:
        await manager.close_for_loop(asyncio.get_running_loop())
        _scoped_client_manager.reset(token)


async def aclose_for_loop(loop: asyncio.AbstractEventLoop | None = None) -> None:
    await _current_client_manager().close_for_loop(loop or asyncio.get_running_loop())


@overload
async def request(
    method: str, url: str, *, stream: Literal[True], **kwargs: Any
) -> _AsyncStreamResponse: ...


@overload
async def request(
    method: str, url: str, *, stream: Literal[False] = False, **kwargs: Any
) -> httpx.Response: ...


async def request(method: str, url: str, **kwargs: Any) -> httpx.Response | _AsyncStreamResponse:
    return await _current_client_manager().request(method, url, **kwargs)


@overload
async def get(url: str, *, stream: Literal[True], **kwargs: Any) -> _AsyncStreamResponse: ...


@overload
async def get(url: str, *, stream: Literal[False] = False, **kwargs: Any) -> httpx.Response: ...


async def get(url: str, **kwargs: Any) -> httpx.Response | _AsyncStreamResponse:
    return cast(httpx.Response | _AsyncStreamResponse, await request("GET", url, **kwargs))


@overload
async def post(url: str, *, stream: Literal[True], **kwargs: Any) -> _AsyncStreamResponse: ...


@overload
async def post(url: str, *, stream: Literal[False] = False, **kwargs: Any) -> httpx.Response: ...


async def post(url: str, **kwargs: Any) -> httpx.Response | _AsyncStreamResponse:
    return cast(httpx.Response | _AsyncStreamResponse, await request("POST", url, **kwargs))


__all__ = [
    "async_client_scope",
    "get",
    "post",
    "request",
]
