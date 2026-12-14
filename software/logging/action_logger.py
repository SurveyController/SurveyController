from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Mapping
from typing import Protocol

_IMPORTANT_INFO_EVENTS = frozenset(
    {
        ("CONFIG", "change_config_directory"),
        ("CONFIG", "change_proxy_source"),
        ("CONFIG", "load_config"),
        ("CONFIG", "reset_ui_settings"),
        ("CONFIG", "save_config"),
        ("CONFIG", "toggle_random_ip"),
        ("RUN", "restart_run"),
        ("RUN", "resume_run"),
        ("RUN", "start_run"),
        ("UI", "parse_survey"),
        ("UPDATE", "check_updates"),
    }
)


def _normalize_token(value: object, fallback: str) -> str:
    text = str(value or "").strip()
    return "_".join(text.split()) if text else fallback


def _normalize_payload_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return "_".join(str(value).strip().split())


def _normalize_payload(payload: Mapping[str, object] | None) -> dict[str, str]:
    if not isinstance(payload, Mapping):
        return {}
    return {
        k: v
        for key, value in payload.items()
        if (k := _normalize_token(key, "field").lower()) and (v := _normalize_payload_value(value))
    }


def _normalize_detail(detail: str | BaseException | None) -> str:
    return " ".join(str(detail or "").replace("\r", " ").replace("\n", " ").split())


def _should_emit_action_log(scope: str, event: str, level: int, result: str) -> bool:
    if level >= logging.WARNING or _normalize_token(result, "unknown").lower() in {
        "blocked",
        "failed",
        "error",
        "cancelled",
    }:
        return True
    return (
        _normalize_token(scope, "UI").upper(),
        _normalize_token(event, "unknown").lower(),
    ) in _IMPORTANT_INFO_EVENTS


def log_action(
    scope: str,
    event: str,
    target: str,
    page: str,
    *,
    result: str = "requested",
    level: int = logging.INFO,
    detail: str | BaseException | None = None,
    payload: Mapping[str, object] | None = None,
) -> None:
    if not _should_emit_action_log(scope, event, level, result):
        return
    normalized_scope = _normalize_token(scope, "UI").upper()
    normalized_event = _normalize_token(event, "unknown").lower()
    normalized_target = _normalize_token(target, "unknown").lower()
    normalized_page = _normalize_token(page, "unknown").lower()
    normalized_result = _normalize_token(result, "unknown").lower()
    normalized_payload = _normalize_payload(payload)
    message_parts = [
        f"[{normalized_scope}]",
        f"event={normalized_event}",
        f"target={normalized_target}",
        f"page={normalized_page}",
        f"result={normalized_result}",
        *(f"{k}={v}" for k, v in normalized_payload.items()),
    ]
    if normalized_detail := _normalize_detail(detail):
        message_parts.append(f'detail="{normalized_detail.replace(chr(34), chr(39))}"')
    extra: dict[str, str | dict[str, str]] = {
        "event": normalized_event,
        "target": normalized_target,
        "page": normalized_page,
        "result": normalized_result,
        "log_scope": normalized_scope,
    }
    if normalized_payload:
        extra["event_payload"] = dict(normalized_payload)
    logging.log(level, " ".join(message_parts), extra=extra)


class ActionSignal(Protocol):
    def connect(self, slot: Callable[..., object], /) -> object: ...


def bind_logged_action[R](
    signal: ActionSignal,
    callback: Callable[..., R],
    *,
    scope: str,
    event: str,
    target: str,
    page: str,
    result: str = "requested",
    level: int = logging.INFO,
    detail: str | BaseException | None = None,
    payload_factory: Callable[..., Mapping[str, object] | None] | None = None,
    forward_signal_args: bool = True,
) -> Callable[..., R]:
    @functools.wraps(callback)
    def _wrapped(*args: object, **kwargs: object) -> R:
        payload: Mapping[str, object] | None = None
        if payload_factory is not None:
            try:
                payload = payload_factory(*args, **kwargs)
            except Exception as exc:
                logging.debug("bind_logged_action payload_factory failed: %s", exc, exc_info=True)
        log_action(
            scope, event, target, page, result=result, level=level, detail=detail, payload=payload
        )
        return callback(*args, **kwargs) if forward_signal_args else callback()

    signal.connect(_wrapped)
    return _wrapped
