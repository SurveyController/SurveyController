import logging
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import urlsplit

from software.core.task import ProxyLease
from software.logging.log_utils import log_suppressed_exception
from software.network.config import PROXY_SOURCE_DEFAULT, PROXY_TTL_GRACE_SECONDS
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


def normalize_proxy_address(proxy_address: str | None) -> str | None:
    normalized = (proxy_address or "").strip()
    if not normalized:
        return None
    return normalized if "://" in normalized else f"http://{normalized}"


def _format_host_port(hostname: str, port: int | None) -> str:
    if not hostname:
        return ""
    if port is None:
        return hostname
    return (
        f"[{hostname}]:{port}"
        if ":" in hostname and not hostname.startswith("[")
        else f"{hostname}:{port}"
    )


def mask_proxy_for_log(proxy_address: str | None) -> str:
    text = str(proxy_address or "").strip()
    if not text:
        return ""
    try:
        parsed = urlsplit(text if "://" in text else f"http://{text}")
        if host_port := _format_host_port(parsed.hostname or "", parsed.port):
            return host_port
    except Exception as exc:
        log_suppressed_exception("random_ip._mask_proxy_for_log parse proxy", exc)
    raw = text.split("://", 1)[-1].split("/", 1)[0]
    return raw.split("@", 1)[-1]


def _parse_expire_at_to_ts(expire_at: str | None) -> float:
    text = str(expire_at or "").strip()
    if not text:
        return 0.0
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        logging.info("代理 expire_at 解析失败：%s", text, exc_info=True)
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return float(parsed.astimezone(UTC).timestamp())


def _build_proxy_lease(
    proxy_address: str | None,
    *,
    expire_at: str | None = None,
    poolable: bool = True,
    source: str = "",
) -> ProxyLease | None:
    normalized = normalize_proxy_address(proxy_address)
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


def coerce_proxy_lease(item: object, *, source: str = "") -> ProxyLease | None:
    if isinstance(item, ProxyLease):
        normalized = normalize_proxy_address(item.address)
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
        if address and item.get("port") and isinstance(address, str) and ":" not in address:
            address = f"{address}:{item.get('port')}"
        return _build_proxy_lease(
            address,
            expire_at=item.get("expire_at"),
            poolable=bool(item.get("poolable", True)),
            source=str(item.get("source") or source or "").strip(),
        )
    return None


def get_proxy_required_ttl_seconds(
    answer_duration_range_seconds: tuple[int, int] | None, *, survey_provider: str | None = None
) -> int:
    max_seconds = 0
    if (
        isinstance(answer_duration_range_seconds, (list, tuple))
        and len(answer_duration_range_seconds) >= 1
    ):
        idx = 1 if len(answer_duration_range_seconds) >= 2 else 0
        max_seconds = _to_non_negative_int(answer_duration_range_seconds[idx], 0)
    normalized_provider = str(survey_provider or "").strip().lower()
    if normalized_provider in {SURVEY_PROVIDER_WJX, SURVEY_PROVIDER_QQ, SURVEY_PROVIDER_CREDAMO}:
        return HTTP_PROXY_MIN_REMAINING_TTL_SECONDS
    if normalized_provider:
        minute = get_proxy_minute_by_answer_seconds(
            max_seconds, survey_provider=normalized_provider
        )
        if minute > 0:
            return int(minute) * 60
    return max(0, int(max_seconds)) + PROXY_TTL_GRACE_SECONDS


def proxy_lease_has_sufficient_ttl(lease: ProxyLease | None, *, required_ttl_seconds: int) -> bool:
    if lease is None:
        return False
    expire_ts = float(getattr(lease, "expire_ts", 0.0) or 0.0)
    return expire_ts <= 0 or (expire_ts - time.time()) >= max(0, int(required_ttl_seconds or 0))


def _build_default_proxy_lease(
    payload: Mapping[str, object], *, source: str = PROXY_SOURCE_DEFAULT
) -> ProxyLease | None:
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
    if not expire_at:
        logging.warning("默认随机IP响应缺少 expire_at，该代理仅允许立即使用，不会进入代理池")
    return _build_proxy_lease(raw, expire_at=expire_at, poolable=bool(expire_at), source=source)


def _build_default_proxy_leases_from_batch(
    payload: Mapping[str, object], *, source: str = PROXY_SOURCE_DEFAULT
) -> list[ProxyLease]:
    raw_items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list):
        return []
    leases: list[ProxyLease] = []
    for raw in raw_items:
        if isinstance(raw, dict) and (lease := _build_default_proxy_lease(raw, source=source)):
            leases.append(lease)
            logging.info("获取到代理: %s", mask_proxy_for_log(lease.address))
    return leases


_normalize_proxy_address = normalize_proxy_address
_mask_proxy_for_log = mask_proxy_for_log
_coerce_proxy_lease = coerce_proxy_lease

__all__ = [
    "coerce_proxy_lease",
    "get_proxy_required_ttl_seconds",
    "mask_proxy_for_log",
    "normalize_proxy_address",
    "proxy_lease_has_sufficient_ttl",
]
