import json
import logging
import re
import threading
from collections.abc import Mapping
from urllib.parse import parse_qsl, urlsplit

import software.network.http as http_client
from software.core.config.proxy_address import looks_like_ai_key
from software.core.task import ProxyLease
from software.logging.log_utils import log_popup_error, log_suppressed_exception
from software.network.config import (
    PROXY_MAX_PROXIES,
    PROXY_POOL_QUALITY,
    PROXY_SOURCE_CUSTOM,
    PROXY_SOURCE_DEFAULT,
)
from software.network.http.defaults import DEFAULT_HTTP_HEADERS
from software.network.proxy.policy.source import (
    PROXY_SOURCE_BENEFIT,
    PROXY_UPSTREAM_BENEFIT,
    PROXY_UPSTREAM_DEFAULT,
    _normalize_area_code,
    _resolve_default_pool_by_area,
    get_effective_proxy_api_url,
    get_proxy_area_code,
    get_proxy_occupy_minute,
    get_proxy_source,
    get_proxy_upstream,
    has_custom_proxy_api_override,
    is_custom_proxy_source,
    is_official_proxy_source,
)
from software.network.proxy.pool.pool import (
    _build_default_proxy_lease,
    _build_default_proxy_leases_from_batch,
    _build_proxy_lease,
    _mask_proxy_for_log,
)
from software.network.proxy.session.auth import extract_proxy_async, format_random_ip_error
from software.network.proxy.session.models import RandomIPAuthError

_IP_PORT_RE = re.compile(
    r"(?:https?://)?(?:([^\s:@/,]+):([^\s:@/,]+)@)?((?:\d{1,3}\.){3}\d{1,3}):(\d{2,5})"
)
_FATAL_PATTERNS = (
    (r"白名单", "请先添加当前IP到代理商白名单"),
    (r"secret.*密匙错误", "API密钥错误，请检查配置"),
    (r"套餐余量不足", "套餐余量不足，请充值"),
    (r"套餐已过期", "套餐已过期，请续费"),
    (r"套餐被禁用", "套餐已被禁用，请联系代理商"),
    (r"身份未认证", "请先完成实名认证"),
    (r"用户被禁用", "账号已被禁用，请联系代理商"),
)
_FATAL_AUTH_DETAILS = frozenset(
    {
        "insufficient_quota",
        "not_authenticated",
        "invalid_access_token",
        "session_changed",
        "invalid_user_id",
        "user_id_required",
        "unauthorized",
        "device_banned",
        "user_banned",
        "user_expired",
        "device_owned_by_other_user",
        "invalid_request_body",
        "minute_not_allowed",
        "pool_not_allowed",
        "area_not_allowed",
        "invalid_area",
        "invalid_upstream",
        "minute_not_supported_for_idiot",
        "invalid_area_for_idiot",
    }
)
_UPSTREAM_TO_SOURCE = {
    PROXY_UPSTREAM_BENEFIT: PROXY_SOURCE_BENEFIT,
    PROXY_UPSTREAM_DEFAULT: PROXY_SOURCE_DEFAULT,
}


class AreaProxyQualityError(RuntimeError):
    pass


class ProxyApiFatalError(RuntimeError):
    pass


def _normalize_expected_proxy_count(expected_count: int | str) -> int:
    try:
        parsed = int(expected_count)
    except Exception:
        parsed = 1
    return max(1, min(PROXY_MAX_PROXIES, parsed))


def _normalize_final_upstream(value: object) -> str:
    upstream = str(value or "").strip().lower()
    return upstream if upstream in _UPSTREAM_TO_SOURCE else ""


def _resolve_final_source(final_upstream: str, fallback_source: str) -> str:
    return _UPSTREAM_TO_SOURCE.get(final_upstream, fallback_source)


def _extract_proxy_from_string(s: str) -> str | None:
    if not isinstance(s, str):
        return None
    m = _IP_PORT_RE.search(s.strip())
    if not m:
        return None
    user, pwd, ip, port = m.groups()
    return f"{user}:{pwd}@{ip}:{port}" if user and pwd else f"{ip}:{port}"


def _extract_proxy_from_dict(obj: Mapping[str, object]) -> str | None:
    if not isinstance(obj, dict):
        return None
    ip = str(obj.get("ip") or obj.get("IP") or obj.get("host") or "").strip()
    port = str(obj.get("port") or obj.get("Port") or obj.get("PORT") or "").strip()
    if ip and port:
        user = str(obj.get("account") or obj.get("username") or obj.get("user") or "").strip()
        pwd = str(obj.get("password") or obj.get("pwd") or obj.get("pass") or "").strip()
        return f"{user}:{pwd}@{ip}:{port}" if user and pwd else f"{ip}:{port}"
    for v in obj.values():
        if isinstance(v, str) and (proxy := _extract_proxy_from_string(v)):
            return proxy
    return None


def _recursive_find_proxies(data: object, results: list[str], depth: int = 0) -> None:
    if depth > 10:
        return
    if isinstance(data, dict):
        if proxy := _extract_proxy_from_dict(data):
            results.append(proxy)
            return
        for value in data.values():
            _recursive_find_proxies(value, results, depth + 1)
    elif isinstance(data, list):
        for item in data:
            _recursive_find_proxies(item, results, depth + 1)
    elif isinstance(data, str) and (proxy := _extract_proxy_from_string(data)):
        results.append(proxy)


def _parse_proxy_payload(text: str) -> list[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON解析失败: {e}") from e
    candidates: list[str] = []
    _recursive_find_proxies(data, candidates)
    if not candidates:
        raise ValueError("返回数据中无有效代理地址")
    unique = list(dict.fromkeys(candidates))
    for addr in unique:
        logging.info(f"获取到代理: {_mask_proxy_for_log(addr)}")
    return unique


def _is_area_quality_retry_payload(payload: object) -> bool:
    return (
        isinstance(payload, dict)
        and str(payload.get("code")) == "-1"
        and str(payload.get("status")) == "200"
        and str(payload.get("message") or "").strip() == "请重试"
        and payload.get("data") is None
    )


def _handle_area_quality_failure(stop_signal: threading.Event | None = None) -> None:
    log_popup_error("地区代理不可用", "当前地区IP质量差，建议切换其他地区")
    if stop_signal:
        try:
            if not stop_signal.is_set():
                stop_signal.set()
        except Exception as exc:
            log_suppressed_exception("random_ip._handle_area_quality_failure set stop_signal", exc)


def _is_default_batch_extract_payload(payload: object) -> bool:
    return isinstance(payload, dict) and isinstance(payload.get("items"), list)


def _extract_custom_api_error(data: object) -> str | None:
    if not isinstance(data, dict) or data.get("code") == 0:
        return None
    message = str(data.get("message") or "").strip()
    if not message:
        return None
    return next(
        (msg for pat, msg in _FATAL_PATTERNS if re.search(pat, message, re.IGNORECASE)), None
    )


def _proxy_api_candidates(proxy_url: str | None) -> list[str]:
    url = proxy_url or get_effective_proxy_api_url()
    if not url:
        raise RuntimeError("自定义代理API地址不能为空，请先在设置中填写API地址")
    return [url]


def _warn_custom_api_returned_large_batch(returned_count: int, requested_count: int) -> None:
    requested, returned = max(1, int(requested_count or 1)), max(0, int(returned_count or 0))
    if returned > int(requested * 1.2):
        logging.warning(
            "自定义代理API返回 %s 个有效代理，当前运行本轮请求 %s 个，将缓存到代理池并按任务并发逐个使用。可能会引发代理池余额浪费",
            returned,
            requested,
        )


def _extract_minute_from_url(url: str) -> int | None:
    try:
        for key, value in parse_qsl(urlsplit(url).query):
            if key.lower() == "minute":
                return int(value)
    except Exception:
        pass
    return None


def _check_minute_conflict(url: str) -> str | None:
    minute = _extract_minute_from_url(url)
    occupy_minute = get_proxy_occupy_minute()
    if minute is not None and minute < occupy_minute:
        return f"代理时长 ({minute}分钟) 小于当前建议值 ({occupy_minute}分钟，已含安全缓冲)，可能导致作答过程中代理失效"
    return None


def test_custom_proxy_api(url: str) -> tuple[bool, str, list[str]]:
    url = (url or "").strip()
    if looks_like_ai_key(url):
        return False, "代理提取地址不能填写 AI 密钥", []
    if not url:
        return False, "API地址不能为空", []
    if not url.lower().startswith(("http://", "https://")):
        return False, "API地址必须以 http:// 或 https:// 开头", []
    try:
        resp = http_client.get(url, timeout=10, headers=DEFAULT_HTTP_HEADERS)
        resp.raise_for_status()
    except http_client.Timeout:
        return False, "请求超时，请检查网络或API地址", []
    except http_client.ConnectionError:
        return False, "连接失败，请检查API地址是否正确", []
    except http_client.HTTPError as e:
        return False, f"HTTP错误: {e.response.status_code}", []
    except Exception as e:
        return False, f"请求失败: {e}", []

    try:
        if error := _extract_custom_api_error(json.loads(resp.text)):
            return False, error, []
    except Exception:
        pass

    try:
        proxies = _parse_proxy_payload(resp.text)
        if not proxies:
            return False, "未能从返回数据中解析出代理地址", []
        return True, _check_minute_conflict(url) or "", proxies
    except ValueError as e:
        return False, str(e), []
    except Exception as e:
        return False, f"解析失败: {e}", []


def _resolve_official_area_request_value(source: str, area_code: str | None) -> str:
    normalized_area = _normalize_area_code(area_code)
    if not normalized_area:
        return ""
    try:
        from software.network.proxy.areas import resolve_proxy_area_for_source

        return str(resolve_proxy_area_for_source(source, normalized_area) or "").strip()
    except Exception as exc:
        log_suppressed_exception("random_ip._resolve_official_area_request_value", exc)
        return normalized_area


async def fetch_proxy_batch_async(
    expected_count: int = 1,
    *,
    proxy_url: str | None = None,
    notify_on_area_error: bool = True,
    stop_signal: threading.Event | None = None,
) -> list[ProxyLease]:
    expected_count = _normalize_expected_proxy_count(expected_count)
    current_source = get_proxy_source()
    is_custom = is_custom_proxy_source(current_source)
    is_official = is_official_proxy_source(current_source)

    if is_custom:
        if not has_custom_proxy_api_override():
            raise RuntimeError("自定义代理API地址未配置，请在设置中填写API地址")
        proxy_url = get_effective_proxy_api_url()
        logging.info(f"使用自定义代理API: {proxy_url}")

    area_code = get_proxy_area_code()
    has_area = bool(_normalize_area_code(area_code))
    if is_official and not is_custom:
        upstream = get_proxy_upstream(current_source)
        minute = 1 if upstream != "default" else int(get_proxy_occupy_minute() or 1)
        pool = _resolve_default_pool_by_area(area_code) or PROXY_POOL_QUALITY
        area_value = _resolve_official_area_request_value(current_source, area_code)
        fetched: list[ProxyLease] = []
        errors: list[str] = []
        while (remaining := expected_count - len(fetched)) > 0:
            try:
                payload = await extract_proxy_async(
                    minute=minute, pool=pool, area=area_value, num=remaining, upstream=upstream
                )
                final_upstream = _normalize_final_upstream(payload.get("provider"))
                final_source = _resolve_final_source(final_upstream, current_source)
                if _is_default_batch_extract_payload(payload):
                    batch_items = _build_default_proxy_leases_from_batch(
                        payload, source=final_source
                    )
                    fetched.extend(batch_items)
                    logging.info(
                        "随机IP提取成功：请求上游=%s，最终成功上游=%s，返回数量=%s",
                        upstream,
                        final_upstream or "unknown",
                        len(batch_items),
                    )
                    break
                lease = _build_default_proxy_lease(payload, source=final_source)
                if lease is not None:
                    fetched.append(lease)
                    logging.info(
                        "随机IP提取成功：请求上游=%s，最终成功上游=%s",
                        upstream,
                        final_upstream or "unknown",
                    )
                    logging.info("获取到代理: %s", _mask_proxy_for_log(lease.address))
            except Exception as exc:
                message = format_random_ip_error(exc)
                if isinstance(exc, RandomIPAuthError) and exc.detail in _FATAL_AUTH_DETAILS:
                    raise ProxyApiFatalError(message) from exc
                errors.append(message)
                break
        if not fetched:
            raise RuntimeError(f"获取随机IP失败: {'; '.join(errors) if errors else '无可用接口'}")
        return fetched[:expected_count]

    candidates: list[str] = []
    errors = []
    for url in _proxy_api_candidates(proxy_url):
        try:
            resp = await http_client.aget(url, timeout=10, headers=DEFAULT_HTTP_HEADERS)
            resp.raise_for_status()
            if is_custom:
                try:
                    error = _extract_custom_api_error(json.loads(resp.text))
                    if error:
                        log_popup_error("代理API错误", error)
                        if stop_signal and not stop_signal.is_set():
                            stop_signal.set()
                        raise ProxyApiFatalError(error)
                except json.JSONDecodeError, ProxyApiFatalError:
                    raise
                except Exception:
                    pass
            if current_source == PROXY_SOURCE_DEFAULT and has_area:
                try:
                    payload = json.loads(resp.text)
                except Exception:
                    payload = None
                if _is_area_quality_retry_payload(payload):
                    if notify_on_area_error:
                        _handle_area_quality_failure(stop_signal)
                    raise AreaProxyQualityError("当前地区IP质量差，建议切换其他地区")
            candidates.extend(_parse_proxy_payload(resp.text))
            if candidates:
                break
        except ProxyApiFatalError, AreaProxyQualityError:
            raise
        except Exception as exc:
            errors.append(str(exc))
    if not candidates:
        raise RuntimeError(f"获取随机IP失败: {'; '.join(errors) if errors else '无可用接口'}")
    seen: set[str] = set()
    normalized: list[ProxyLease] = []
    for item in candidates:
        lease = _build_proxy_lease(item, source=current_source or PROXY_SOURCE_CUSTOM)
        if lease is None or not lease.address or lease.address in seen:
            continue
        seen.add(lease.address)
        normalized.append(lease)
        if len(normalized) >= PROXY_MAX_PROXIES:
            break
    if not normalized:
        raise RuntimeError("随机IP接口返回为空")
    if is_custom:
        _warn_custom_api_returned_large_batch(len(normalized), expected_count)
        return normalized
    return normalized[:expected_count]


__all__ = [
    "AreaProxyQualityError",
    "ProxyApiFatalError",
    "fetch_proxy_batch_async",
    "test_custom_proxy_api",
]
