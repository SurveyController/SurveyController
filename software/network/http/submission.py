from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Protocol, TypedDict, Unpack

import httpx
from surveycore.core.engine.stop_signal import StopSignalLike

from .client_policy import RequestOptions

_SUBMISSION_TIMEOUT = httpx.Timeout(30, read=45)
_SUBMISSION_RETRIES = 3
_CONNECTION_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError, httpx.PoolTimeout)
_RETRYABLE_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


class TraceRequest(Protocol):
    @property
    def method(self) -> bytes: ...


class TraceInfo(TypedDict):
    request: TraceRequest


class SubmissionConnectionError(httpx.TransportError):
    def __init__(self, cause: httpx.TransportError) -> None:
        detail = str(cause)
        super().__init__(f"{type(cause).__name__}: {detail}" if detail else type(cause).__name__)
        self.pool_timeout = isinstance(cause, httpx.PoolTimeout)


async def post_submission(
    post: Callable[..., Awaitable[httpx.Response]],
    url: str,
    *,
    stop_signal: StopSignalLike | None = None,
    proxy_expire_ts: float | None = None,
    **kwargs: Unpack[RequestOptions],
) -> httpx.Response:
    try:
        return await _post_once(post, url, **kwargs)
    except _RETRYABLE_ERRORS as exc:
        last_uncertain_error = exc

    for retry in range(1, _SUBMISSION_RETRIES + 1):
        if stop_signal is not None and stop_signal.is_set():
            break
        if proxy_expire_ts is not None and proxy_expire_ts <= time.time():
            logging.warning("提交代理已过期或无有效期，跳过剩余重试")
            break
        logging.info("提交响应中断，重试 %s/%s", retry, _SUBMISSION_RETRIES)
        try:
            return await _post_once(post, url, **kwargs)
        except SubmissionConnectionError:
            continue
        except _RETRYABLE_ERRORS as exc:
            last_uncertain_error = exc
    raise last_uncertain_error


async def _post_once(
    post: Callable[..., Awaitable[httpx.Response]], url: str, **kwargs: Unpack[RequestOptions]
) -> httpx.Response:
    request_started = False
    proxy_connect_started = False

    async def trace(event: str, info: TraceInfo) -> None:
        nonlocal request_started, proxy_connect_started
        if event.endswith(".send_request_headers.started"):
            if info["request"].method == b"CONNECT":
                proxy_connect_started = True
            else:
                request_started = True

    try:
        return await post(url, timeout=_SUBMISSION_TIMEOUT, extensions={"trace": trace}, **kwargs)
    except httpx.TransportError as exc:
        if not request_started and (proxy_connect_started or isinstance(exc, _CONNECTION_ERRORS)):
            raise SubmissionConnectionError(exc) from exc
        raise
