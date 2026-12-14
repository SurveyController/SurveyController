from __future__ import annotations

import logging
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from .models import RandomIPAuthError, RandomIPSession


def _to_non_negative_int(value: object, default: int = 0) -> int:
    if not isinstance(value, (str, int, float, Decimal)):
        return max(0, default)
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return max(0, default)


def _to_decimal(value: object) -> Decimal | None:
    if isinstance(value, Decimal):
        parsed = value
    else:
        try:
            text = str(value).strip()
            parsed = Decimal(text) if text else None
        except Exception, InvalidOperation:
            return None
    return parsed if parsed is not None and parsed.is_finite() else None


def _to_non_negative_quota(value: object, default: float = 0.0) -> float:
    parsed = _to_decimal(value)
    if parsed is None:
        parsed = _to_decimal(default) or Decimal("0")
    return 0.0 if parsed < 0 else float(parsed)


def _to_optional_non_negative_quota(value: object) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    parsed = _to_decimal(value)
    return None if (parsed is None or parsed < 0) else float(parsed)


def format_quota_value(value: object) -> str:
    parsed = _to_decimal(value)
    if parsed is None or parsed < 0:
        parsed = Decimal("0")
    normalized = (
        parsed.quantize(Decimal(1)) if parsed == parsed.to_integral() else parsed.normalize()
    )
    text = format(normalized, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def _is_valid_user_id(value: object) -> bool:
    if not isinstance(value, (str, int, float, Decimal)):
        return False
    try:
        return int(value) > 0
    except (TypeError, ValueError, OverflowError):
        return False


def _require_valid_user_id(value: object) -> int:
    if not _is_valid_user_id(value):
        raise RandomIPAuthError("invalid_response:user_id_invalid")
    if not isinstance(value, (str, int, float, Decimal)):
        raise RandomIPAuthError("invalid_response:user_id_invalid")
    return int(value)


def _to_optional_bool(value: object) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


def _can_trust_quota_numbers(*, total_quota: float, used_quota: float) -> bool:
    return _to_non_negative_quota(total_quota) > 0 or _to_non_negative_quota(used_quota) > 0


def _normalize_quota_known(
    *, user_id: object, total_quota: float, used_quota: float, quota_known: bool | None
) -> bool:
    if not _is_valid_user_id(user_id) or quota_known is False:
        return False
    return quota_known is True or _can_trust_quota_numbers(
        total_quota=total_quota, used_quota=used_quota
    )


def _session_state_name(session: RandomIPSession) -> str:
    if not _is_valid_user_id(session.user_id):
        return "anonymous"
    return "ready" if session.access_token else "legacy"


def _normalize_quota_state(
    *,
    remaining_quota: object = None,
    total_quota: object = None,
    used_quota: object = None,
    default_total_quota: float = 0.0,
) -> tuple[float, float, float]:
    has_remaining, has_used = remaining_quota is not None, used_quota is not None
    remaining = _to_non_negative_quota(remaining_quota) if has_remaining else 0.0
    total = _to_non_negative_quota(total_quota, default_total_quota)
    if has_used:
        used = _to_non_negative_quota(used_quota)
        total = max(total, used)
        return (min(remaining, total) if has_remaining else max(0.0, total - used)), total, used
    if has_remaining:
        total = max(total, remaining)
        return remaining, total, max(0.0, total - remaining)
    total = max(0.0, total)
    return total, total, 0.0


def _read_payload_quota_number(
    data: Mapping[str, object], key: str, *, log_context: str
) -> float | None:
    if key not in data:
        return None
    parsed = _to_optional_non_negative_quota(data.get(key))
    if parsed is None:
        logging.warning("%s 中的额度字段无效：field=%s value=%r", log_context, key, data.get(key))
    return parsed


def _resolve_quota_from_payload(
    data: Mapping[str, object], *, log_context: str
) -> tuple[float, float, float]:
    remaining = _read_payload_quota_number(data, "remaining_quota", log_context=log_context)
    total = _read_payload_quota_number(data, "total_quota", log_context=log_context)
    used = _read_payload_quota_number(data, "used_quota", log_context=log_context)
    if remaining is None or total is None:
        raise RandomIPAuthError(f"invalid_response:quota_missing:{log_context}")
    return _normalize_quota_state(remaining_quota=remaining, total_quota=total, used_quota=used)


def _build_quota_snapshot(session: RandomIPSession) -> dict[str, float | bool]:
    remaining, total, used = _normalize_quota_state(
        remaining_quota=session.remaining_quota,
        total_quota=session.total_quota,
        used_quota=session.used_quota,
    )
    return {
        "used_quota": used,
        "total_quota": total,
        "remaining_quota": remaining,
        "quota_known": bool(session.quota_known),
    }
