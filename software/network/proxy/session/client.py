from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Concatenate, NoReturn, Protocol, TypedDict

from httpx import Response

import software.network.http as http_client
from software.network.http.defaults import DEFAULT_HTTP_HEADERS

from .models import RandomIPAuthError
from .normalize import _to_non_negative_int, _to_non_negative_quota

_LOG_BODY_PREVIEW_LIMIT = 320
_SENSITIVE_PREVIEW_PATTERNS = (
    (
        re.compile(
            r'("?(?:access_token|refresh_token|account|password|card_code|redeem_card_code)"?\s*:\s*")[^"]*(")',
            re.IGNORECASE,
        ),
        r"\1***\2",
    ),
    (re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s]+", re.IGNORECASE), r"\1***"),
)


class JsonResponse(Protocol):
    @property
    def headers(self) -> Mapping[str, str]: ...
    @property
    def text(self) -> str: ...
    @property
    def status_code(self) -> int: ...
    def json(self) -> object: ...


class ExtractRequest(TypedDict, total=False):
    user_id: int
    minute: int
    pool: str
    upstream: str
    num: int
    area: str


class ProxyItem(TypedDict, total=False):
    host: str
    port: int
    account: str
    password: str
    expire_at: str


class ExtractResult(ProxyItem, total=False):
    items: list[ProxyItem]
    provider: str
    remaining_quota: float
    total_quota: float
    used_quota: float
    quota_cost: float
    quota_cost_total: float
    requested_count: int
    returned_count: int


def _build_headers(*, access_token: str = "", device_id: str = "") -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        **DEFAULT_HTTP_HEADERS,
        **({"Authorization": f"Bearer {access_token}"} if access_token else {}),
        **({"X-Device-ID": device_id} if device_id else {}),
    }


def _preview_text(value: object, *, limit: int = _LOG_BODY_PREVIEW_LIMIT) -> str:
    text = str(value or "").strip()
    if not text:
        return "<empty>"
    for pattern, replacement in _SENSITIVE_PREVIEW_PATTERNS:
        text = pattern.sub(replacement, text)
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    return f"{text[:limit]}...(truncated)" if len(text) > limit else text


def _response_header_value(response: JsonResponse, header_name: str) -> str:
    headers = response.headers or {}
    return str(headers.get(header_name) or headers.get(header_name.lower()) or "").strip()


def _response_content_type(response: JsonResponse) -> str:
    return _response_header_value(response, "Content-Type")


def _response_body_preview(response: JsonResponse) -> str:
    try:
        return _preview_text(response.text)
    except Exception as exc:
        return f"<unavailable:{exc}>"


def _log_extract_proxy_issue(
    message: str,
    *,
    request_body: ExtractRequest,
    attempt: int,
    response: JsonResponse | None = None,
    error: BaseException | None = None,
) -> None:
    detail = (
        error.detail
        if isinstance(error, RandomIPAuthError)
        else (str(error) if error is not None else "")
    )
    logging.warning(
        "%s attempt=%s status=%s detail=%s minute=%s pool=%s area=%s upstream=%s num=%s cf_ray=%s content_type=%s response=%s",
        message,
        int(attempt),
        int(response.status_code or 0) if response is not None else 0,
        detail,
        request_body.get("minute"),
        request_body.get("pool"),
        request_body.get("area", ""),
        request_body.get("upstream", ""),
        request_body.get("num", 1),
        _response_header_value(response, "CF-RAY") if response is not None else "",
        _response_content_type(response) if response is not None else "",
        _response_body_preview(response) if response is not None else "<no-response>",
    )


def _extract_error_payload(
    response: JsonResponse, *, sensitive_values: tuple[str, ...] = ()
) -> RandomIPAuthError:
    try:
        retry_after = int((response.headers or {}).get("Retry-After") or 0)
    except Exception:
        retry_after = 0
    try:
        payload = response.json()
    except Exception:
        payload = None
    detail = ""
    if isinstance(payload, dict):
        detail = str(payload.get("detail") or "").strip()
        retry_after = max(
            retry_after, _to_non_negative_int(payload.get("retry_after_seconds"), retry_after)
        )
    status_code = int(response.status_code or 0)
    detail = detail or f"http_{status_code}"
    for value in sensitive_values:
        if value:
            detail = detail.replace(value, "***")
    return RandomIPAuthError(detail, status_code=status_code, retry_after_seconds=retry_after)


def _network_error_detail(exc: BaseException) -> str:
    message = str(exc).strip()
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


async def _arequest_json[**P](
    fn: Callable[Concatenate[str, P], Awaitable[Response]],
    url: str,
    *args: P.args,
    **kwargs: P.kwargs,
) -> Response:
    from .auth import _endpoint_name

    try:
        return await fn(url, *args, **kwargs)
    except Exception as exc:
        detail = _network_error_detail(exc)
        logging.warning("随机IP异步请求失败：endpoint=%s error=%s", _endpoint_name(url), detail)
        raise RandomIPAuthError(f"network_error:{detail}") from exc


async def _apost_json(
    url: str,
    *,
    json_body: Mapping[str, str | int] | ExtractRequest,
    headers: dict[str, str] | None = None,
    request_timeout: float = 10,
) -> Response:
    return await _arequest_json(
        http_client.apost,
        url,
        json=json_body,
        headers=headers or _build_headers(),
        timeout=request_timeout,
    )


async def _aget_json(url: str, *, headers: dict[str, str], request_timeout: float = 10) -> Response:
    return await _arequest_json(http_client.aget, url, headers=headers, timeout=request_timeout)


def _extract_proxy_item(data: Mapping[str, object]) -> ProxyItem | None:
    host = str(data.get("host") or "").strip()
    port = _to_non_negative_int(data.get("port"), 0)
    account = str(data.get("account") or "").strip()
    password = str(data.get("password") or "").strip()
    if not (host and port > 0 and account and password):
        return None
    return {
        "host": host,
        "port": port,
        "account": account,
        "password": password,
        "expire_at": str(data.get("expire_at") or "").strip(),
    }


def _normalize_extract_provider(value: object) -> str:
    provider = str(value or "").strip().lower()
    return provider if provider in {"default", "idiot"} else ""


def _fail_extract(
    message: str, request_body: ExtractRequest, attempt: int, response: JsonResponse
) -> NoReturn:
    _log_extract_proxy_issue(message, request_body=request_body, attempt=attempt, response=response)
    raise RandomIPAuthError("invalid_response")


def _finalize_extract(
    data: Mapping[str, object], *, log_context: str, expected_revision: int | None
) -> ExtractResult:
    from .auth import _apply_quota_payload

    session = _apply_quota_payload(
        data, log_context=log_context, expected_revision=expected_revision
    )
    return {
        "remaining_quota": session.remaining_quota,
        "total_quota": session.total_quota,
        "used_quota": session.used_quota,
        "provider": _normalize_extract_provider(data.get("provider")),
    }


def _parse_single_extract_payload(
    data: Mapping[str, object],
    *,
    request_body: ExtractRequest,
    attempt: int,
    response: JsonResponse,
    expected_revision: int | None = None,
) -> ExtractResult:
    item = _extract_proxy_item(data)
    if item is None:
        _fail_extract(
            "随机IP提取响应缺少 host/port/account/password", request_body, attempt, response
        )
    return {
        **item,
        "quota_cost": _to_non_negative_quota(data.get("quota_cost"), 0.0),
        **_finalize_extract(
            data, log_context="随机IP提取响应", expected_revision=expected_revision
        ),
    }


def _parse_batch_extract_payload(
    data: Mapping[str, object],
    *,
    request_body: ExtractRequest,
    attempt: int,
    response: JsonResponse,
    expected_revision: int | None = None,
) -> ExtractResult:
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        _fail_extract("随机IP批量提取响应缺少 items", request_body, attempt, response)
    items = [
        item
        for raw in raw_items
        if isinstance(raw, dict) and (item := _extract_proxy_item(raw)) is not None
    ]
    if not items:
        _fail_extract("随机IP批量提取响应中无有效 IP", request_body, attempt, response)
    return {
        "items": items,
        "requested_count": max(
            1, _to_non_negative_int(data.get("requested_count"), request_body.get("num", 1))
        ),
        "returned_count": min(
            max(1, _to_non_negative_int(data.get("returned_count"), len(items))), len(items)
        ),
        "quota_cost_total": _to_non_negative_quota(data.get("quota_cost_total"), 0.0),
        **_finalize_extract(
            data, log_context="随机IP批量提取响应", expected_revision=expected_revision
        ),
    }
