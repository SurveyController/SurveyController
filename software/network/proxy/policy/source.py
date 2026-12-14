import logging
import threading
from dataclasses import dataclass
from typing import Any

from software.core.config.proxy_address import looks_like_ai_key
from software.network.config import (
    IP_EXTRACT_ENDPOINT,
    PROXY_MINUTE_OPTIONS,
    PROXY_POOL_QUALITY,
    PROXY_QUOTA_COST_MAP,
    PROXY_SOURCE_CUSTOM,
    PROXY_SOURCE_DEFAULT,
    PROXY_TTL_GRACE_SECONDS,
)
from software.network.proxy.session.auth import (
    get_quota_snapshot,
    get_session_snapshot,
    has_authenticated_session,
    has_unknown_local_quota,
    is_quota_exhausted,
)
from software.providers.common import (
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
)

PROXY_SOURCE_BENEFIT = "benefit"
PROXY_UPSTREAM_DEFAULT = "default"
PROXY_UPSTREAM_BENEFIT = "idiot"
_SUPPORTED_PROXY_SOURCES = frozenset(
    {PROXY_SOURCE_DEFAULT, PROXY_SOURCE_BENEFIT, PROXY_SOURCE_CUSTOM}
)
_OFFICIAL_PROXY_SOURCES = frozenset({PROXY_SOURCE_DEFAULT, PROXY_SOURCE_BENEFIT})
_FIXED_MINUTE_PROVIDERS = frozenset(
    {SURVEY_PROVIDER_WJX, SURVEY_PROVIDER_QQ, SURVEY_PROVIDER_CREDAMO}
)
_DURATION_TO_MINUTE_BUCKETS = ((59, 1), (180, 3), (300, 5), (600, 10), (900, 15))
_FIXED_MINUTE_LOG_TEMPLATES = {
    SURVEY_PROVIDER_WJX: "问卷星代理 minute 已固定为 %s（min=%s秒, max=%s秒）",
    SURVEY_PROVIDER_QQ: "腾讯问卷代理 minute 已固定为 %s（min=%s秒, max=%s秒，提交时长仍按运行参数写入）",
    SURVEY_PROVIDER_CREDAMO: "见数代理 minute 已固定为 %s（min=%s秒, max=%s秒，提交时长仍按运行参数写入）",
}

_config_lock = threading.Lock()
_proxy_api_url_override: str | None = None
_proxy_area_code_override: str | None = None
_current_proxy_source: str = PROXY_SOURCE_DEFAULT
_proxy_occupy_minute: int = 1


@dataclass(frozen=True)
class ProxySettings:
    source: str
    custom_api_url: str
    area_code: str | None
    default_area_code: str
    occupy_minute: int


def normalize_proxy_source(source: str | None) -> str:
    try:
        cleaned = str(source or "").strip().lower()
    except Exception:
        cleaned = ""
    return cleaned if cleaned in _SUPPORTED_PROXY_SOURCES else PROXY_SOURCE_DEFAULT


def set_proxy_source(source: str) -> None:
    global _current_proxy_source
    normalized = normalize_proxy_source(source)
    with _config_lock:
        _current_proxy_source = normalized
    logging.debug("代理源已切换为: %s", normalized)


def get_proxy_source() -> str:
    with _config_lock:
        return normalize_proxy_source(_current_proxy_source)


def _resolve_source(source: str | None = None) -> str:
    return get_proxy_source() if source is None else normalize_proxy_source(source)


def is_custom_proxy_source(source: str | None = None) -> bool:
    return _resolve_source(source) == PROXY_SOURCE_CUSTOM


def is_official_proxy_source(source: str | None = None) -> bool:
    return _resolve_source(source) in _OFFICIAL_PROXY_SOURCES


def get_proxy_upstream(source: str | None = None) -> str:
    return (
        PROXY_UPSTREAM_BENEFIT
        if _resolve_source(source) == PROXY_SOURCE_BENEFIT
        else PROXY_UPSTREAM_DEFAULT
    )


def _map_answer_seconds_to_proxy_minute(total_seconds: int) -> int:
    seconds = max(0, int(total_seconds))
    return next((m for limit, m in _DURATION_TO_MINUTE_BUCKETS if seconds <= limit), 30)


def get_proxy_required_seconds_by_answer_seconds(total_seconds: int) -> int:
    return max(0, int(total_seconds)) + int(PROXY_TTL_GRACE_SECONDS)


def get_proxy_minute_by_answer_seconds(
    total_seconds: int, *, survey_provider: str | None = None
) -> int:
    if str(survey_provider or "").strip().lower() in _FIXED_MINUTE_PROVIDERS:
        return 1
    minute = int(
        _map_answer_seconds_to_proxy_minute(
            get_proxy_required_seconds_by_answer_seconds(total_seconds)
        )
    )
    return minute if minute in PROXY_MINUTE_OPTIONS else 1


def get_quota_cost_by_minute(minute: int) -> int:
    safe_minute = int(minute) if int(minute) in PROXY_MINUTE_OPTIONS else 1
    return int(PROXY_QUOTA_COST_MAP.get(safe_minute, 1))


def get_random_ip_limit() -> float:
    return max(0.0, float(get_session_snapshot().get("total_quota") or 0.0))


def get_random_ip_counter_snapshot_local() -> tuple[float, float, bool]:
    if is_custom_proxy_source():
        return 0, 0, True
    if has_authenticated_session():
        snapshot = get_quota_snapshot()
        return float(snapshot["used_quota"]), float(snapshot["total_quota"]), False
    return 0.0, 0.0, False


def normalize_random_ip_enabled_value(desired_enabled: bool) -> bool:
    if not desired_enabled:
        return False
    if is_custom_proxy_source():
        return True
    if not has_authenticated_session():
        return False
    snapshot = get_session_snapshot()
    return has_unknown_local_quota(snapshot) or not is_quota_exhausted(snapshot)


def set_proxy_occupy_minute_by_answer_duration(
    answer_duration_range_seconds: tuple[int, int] | None, *, survey_provider: str | None = None
) -> int:
    global _proxy_occupy_minute
    min_seconds = max_seconds = 0
    if (
        isinstance(answer_duration_range_seconds, (list, tuple))
        and len(answer_duration_range_seconds) >= 1
    ):
        min_seconds = _to_non_negative_int(answer_duration_range_seconds[0], 0)
        max_seconds = (
            _to_non_negative_int(answer_duration_range_seconds[1], min_seconds)
            if len(answer_duration_range_seconds) >= 2
            else min_seconds
        )
    max_seconds = max(max_seconds, min_seconds)
    normalized_provider = str(survey_provider or "").strip().lower()
    minute = get_proxy_minute_by_answer_seconds(max_seconds, survey_provider=normalized_provider)
    with _config_lock:
        _proxy_occupy_minute = minute
    template = _FIXED_MINUTE_LOG_TEMPLATES.get(normalized_provider)
    if template:
        logging.info(template, minute, min_seconds, max_seconds)
    else:
        logging.info(
            "已根据作答时长更新代理 minute=%s（provider=%s, min=%s秒, max=%s秒, ttl=%s秒）",
            minute,
            normalized_provider or "unknown",
            min_seconds,
            max_seconds,
            get_proxy_required_seconds_by_answer_seconds(max_seconds),
        )
    return minute


def get_proxy_occupy_minute() -> int:
    with _config_lock:
        minute = int(_proxy_occupy_minute or 1)
    return minute if minute in PROXY_MINUTE_OPTIONS else 1


def _validate_proxy_api_url(api_url: str | None) -> str:
    try:
        cleaned = str(api_url or "").strip()
    except Exception:
        cleaned = ""
    if looks_like_ai_key(cleaned):
        raise ValueError("代理提取地址不能填写 AI 密钥")
    if cleaned and not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("随机IP提取接口必须以 http:// 或 https:// 开头")
    return cleaned


def _normalize_area_code(area_code: str | None) -> str:
    try:
        cleaned = str(area_code or "").strip()
    except Exception:
        cleaned = ""
    return cleaned if (cleaned.isdigit() and len(cleaned) == 6) else ""


def _resolve_default_pool_by_area(area_code: str | None) -> str | None:
    return PROXY_POOL_QUALITY if _normalize_area_code(area_code) else None


def get_default_proxy_area_code() -> str:
    with _config_lock:
        return _normalize_area_code(_proxy_area_code_override)


def get_effective_proxy_api_url() -> str:
    with _config_lock:
        override = (_proxy_api_url_override or "").strip()
        source = normalize_proxy_source(_current_proxy_source)
    return override if is_custom_proxy_source(source) else IP_EXTRACT_ENDPOINT


def get_custom_proxy_api_override() -> str:
    with _config_lock:
        return (_proxy_api_url_override or "").strip()


def has_custom_proxy_api_override() -> bool:
    return bool(get_custom_proxy_api_override())


def is_custom_proxy_api_active() -> bool:
    return is_custom_proxy_source()


def get_proxy_area_code() -> str | None:
    with _config_lock:
        return _proxy_area_code_override


def set_proxy_area_code(area_code: str | None) -> str | None:
    global _proxy_area_code_override
    with _config_lock:
        _proxy_area_code_override = None if area_code is None else _normalize_area_code(area_code)
        return _proxy_area_code_override


def set_proxy_api_override(api_url: str | None) -> str:
    global _proxy_api_url_override
    cleaned = _validate_proxy_api_url(api_url)
    with _config_lock:
        _proxy_api_url_override = cleaned or None
    return get_effective_proxy_api_url()


def get_proxy_settings() -> ProxySettings:
    return ProxySettings(
        source=normalize_proxy_source(get_proxy_source()),
        custom_api_url=get_custom_proxy_api_override(),
        area_code=get_proxy_area_code(),
        default_area_code=get_default_proxy_area_code(),
        occupy_minute=int(get_proxy_occupy_minute() or 1),
    )


def apply_proxy_source_settings(source: str, *, custom_api_url: str | None = None) -> ProxySettings:
    normalized = normalize_proxy_source(source)
    set_proxy_api_override(
        custom_api_url if normalized == PROXY_SOURCE_CUSTOM and custom_api_url else None
    )
    set_proxy_source(normalized)
    return get_proxy_settings()


def apply_proxy_area_code(area_code: str | None) -> ProxySettings:
    set_proxy_area_code(area_code)
    return get_proxy_settings()


def apply_custom_proxy_api(custom_api_url: str | None) -> ProxySettings:
    set_proxy_api_override(custom_api_url or None)
    return get_proxy_settings()


def _to_non_negative_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except Exception:
        return max(0, int(default))
