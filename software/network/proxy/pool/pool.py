import logging
import time
from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple
from urllib.parse import urlsplit

from software.core.task import ProxyLease
from software.logging.log_utils import log_suppressed_exception
from software.network.config import (
    PROXY_SOURCE_DEFAULT,
    PROXY_TTL_GRACE_SECONDS,
)
from software.network.proxy.policy.source import (
    _to_non_negative_int,
    get_proxy_minute_by_answer_seconds,
)
from software.providers.common import (
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
)

HTTP_PROXY_MIN_REMAINING_TTL_SECONDS = 0


def _normalize_proxy_address(proxy_address: Optional[str]) -> Optional[str]:
    if not proxy_address:
        return None
    normalized = proxy_address.strip()
    if not normalized:
        return None
    if "://" not in normalized:
        normalized = f"http://{normalized}"
    return normalized


def _format_host_port(hostname: str, port: Optional[int]) -> str:
    if not hostname:
        return ""
    if port is None:
        return hostname
    if ":" in hostname and not hostname.startswith("["):
        return f"[{hostname}]:{port}"
    return f"{hostname}:{port}"


def _mask_proxy_for_log(proxy_address: Optional[str]) -> str:
    if not proxy_address:
        return ""
    text = str(proxy_address).strip()
    if not text:
        return ""
    candidate = text if "://" in text else f"http://{text}"
    try:
        parsed = urlsplit(candidate)
        host_port = _format_host_port(parsed.hostname or "", parsed.port)
        if host_port:
            return host_port
    except Exception as exc:
        log_suppressed_exception("random_ip._mask_proxy_for_log parse proxy", exc)
    raw = text
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    raw = raw.split("/", 1)[0]
    if "@" in raw:
        raw = raw.split("@", 1)[1]
    return raw


def _parse_expire_at_to_ts(expire_at: Optional[str]) -> float:
    text = str(expire_at or "").strip()
    if not text:
        return 0.0
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        logging.info("代理 expire_at 解析失败：%s", text, exc_info=True)
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return float(parsed.astimezone(timezone.utc).timestamp())


def _build_proxy_lease(
    proxy_address: Optional[str],
    *,
    expire_at: Optional[str] = None,
    poolable: bool = True,
    source: str = "",
) -> Optional[ProxyLease]:
    normalized = _normalize_proxy_address(proxy_address)
    if not normalized:
        return None
    expire_text = str(expire_at or "").strip()
    return ProxyLease(
        address=normalized,
        expire_at=expire_text,
        expire_ts=_parse_expire_at_to_ts(expire_text),
        poolable=bool(poolable),
        source=str(source or "").strip(),
    )


def _coerce_proxy_lease(item: Any, *, source: str = "") -> Optional[ProxyLease]:
    if isinstance(item, ProxyLease):
        normalized = _normalize_proxy_address(item.address)
        if not normalized:
            return None
        if normalized == item.address:
            return item
        return ProxyLease(
            address=normalized,
            expire_at=item.expire_at,
            expire_ts=float(item.expire_ts or 0.0),
            poolable=bool(item.poolable),
            source=item.source,
        )
    if isinstance(item, str):
        return _build_proxy_lease(item, source=source)
    if isinstance(item, dict):
        address = item.get("address") or item.get("proxy") or item.get("host")
        expire_at = item.get("expire_at")
        poolable = bool(item.get("poolable", True))
        item_source = str(item.get("source") or source or "").strip()
        if address and item.get("port") and isinstance(address, str) and ":" not in address:
            address = f"{address}:{item.get('port')}"
        return _build_proxy_lease(
            address, expire_at=expire_at, poolable=poolable, source=item_source
        )
    return None


def get_proxy_required_ttl_seconds(
    answer_duration_range_seconds: Optional[Tuple[int, int]],
    *,
    survey_provider: Optional[str] = None,
) -> int:
    max_seconds = 0
    if isinstance(answer_duration_range_seconds, (list, tuple)):
        if len(answer_duration_range_seconds) >= 2:
            max_seconds = _to_non_negative_int(answer_duration_range_seconds[1], 0)
        elif len(answer_duration_range_seconds) >= 1:
            max_seconds = _to_non_negative_int(answer_duration_range_seconds[0], 0)
    normalized_provider = str(survey_provider or "").strip().lower()
    if normalized_provider in {SURVEY_PROVIDER_WJX, SURVEY_PROVIDER_QQ, SURVEY_PROVIDER_CREDAMO}:
        return HTTP_PROXY_MIN_REMAINING_TTL_SECONDS
    if normalized_provider:
        minute = get_proxy_minute_by_answer_seconds(
            max_seconds,
            survey_provider=normalized_provider,
        )
        if minute > 0:
            return int(minute) * 60
    return max(0, int(max_seconds)) + PROXY_TTL_GRACE_SECONDS


def proxy_lease_has_sufficient_ttl(
    lease: Optional[ProxyLease], *, required_ttl_seconds: int
) -> bool:
    if lease is None:
        return False
    expire_ts = float(getattr(lease, "expire_ts", 0.0) or 0.0)
    if expire_ts <= 0:
        return True
    return (expire_ts - time.time()) >= max(0, int(required_ttl_seconds or 0))


def _build_default_proxy_lease(
    payload: dict[str, Any], *, source: str = PROXY_SOURCE_DEFAULT
) -> Optional[ProxyLease]:
    if not isinstance(payload, dict):
        return None
    host = str(payload.get("host") or "").strip()
    port = _to_non_negative_int(payload.get("port"), 0)
    if not host or port <= 0:
        return None
    account = str(payload.get("account") or "").strip()
    password = str(payload.get("password") or "").strip()
    raw = f"{account}:{password}@{host}:{port}" if account and password else f"{host}:{port}"
    expire_at = str(payload.get("expire_at") or "").strip()
    poolable = True
    if not expire_at:
        logging.warning("默认随机IP响应缺少 expire_at，该代理仅允许立即使用，不会进入代理池")
        poolable = False
    return _build_proxy_lease(raw, expire_at=expire_at, poolable=poolable, source=source)


def _build_default_proxy_leases_from_batch(
    payload: dict[str, Any], *, source: str = PROXY_SOURCE_DEFAULT
) -> List[ProxyLease]:
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return []
    leases: List[ProxyLease] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        lease = _build_default_proxy_lease(raw, source=source)
        if lease is None:
            continue
        leases.append(lease)
        logging.info("获取到代理: %s", _mask_proxy_for_log(lease.address))
    return leases


def normalize_proxy_address(proxy_address: Optional[str]) -> Optional[str]:

    return _normalize_proxy_address(proxy_address)


def mask_proxy_for_log(proxy_address: Optional[str]) -> str:

    return _mask_proxy_for_log(proxy_address)


def coerce_proxy_lease(item: Any, *, source: str = "") -> Optional[ProxyLease]:

    return _coerce_proxy_lease(item, source=source)


__all__ = [
    "coerce_proxy_lease",
    "get_proxy_required_ttl_seconds",
    "mask_proxy_for_log",
    "normalize_proxy_address",
    "proxy_lease_has_sufficient_ttl",
]
