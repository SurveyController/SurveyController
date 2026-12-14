from __future__ import annotations

from typing import ClassVar

from software.core.config.answer_datetime_window import normalize_answer_datetime_window
from software.core.config.codec import (
    DEFAULT_ANSWER_DURATION_RANGE_SECONDS,
    normalize_answer_duration_range,
    normalize_bool,
    normalize_submit_interval,
)
from software.core.config.schema import RuntimeConfig

_SYNC_CONFIG_FIELDS = (
    "target",
    "random_ip_enabled",
    "survey_provider",
    "proxy_source",
    "submit_interval",
    "answer_duration",
    "answer_datetime_window",
)


class RuntimeSettingsState:
    DEFAULTS: ClassVar[dict[str, object]] = {
        "target": 1,
        "threads": 1,
        "random_ip_enabled": False,
        "survey_provider": "wjx",
        "proxy_source": "default",
        "submit_interval": (0, 0),
        "answer_duration": DEFAULT_ANSWER_DURATION_RANGE_SECONDS,
        "answer_datetime_window": ("", ""),
    }

    def __init__(self) -> None:
        self._state: dict[str, object] = {}

    @staticmethod
    def normalize_value(key: str, value: object) -> object:
        if key in {"target", "threads"}:
            if not isinstance(value, str | int | float):
                raise TypeError(f"{key} 必须是数字")
            return max(1, int(value or 1))
        if key == "random_ip_enabled":
            return normalize_bool(value)
        if key == "proxy_source":
            normalized = str(value or "default").strip().lower()
            return normalized if normalized in {"default", "benefit", "custom"} else "default"
        if key == "submit_interval":
            return normalize_submit_interval(value)
        if key == "answer_datetime_window":
            return normalize_answer_datetime_window(value)
        if key == "answer_duration":
            return normalize_answer_duration_range(value)
        return value

    def get(self) -> dict[str, object]:
        return dict(self._state)

    def update(
        self, *, lock_threads: bool = False, **updates: object
    ) -> tuple[dict[str, object], bool]:
        if lock_threads and "threads" in updates:
            updates = {k: v for k, v in updates.items() if k != "threads"}
        normalized = {k: self.normalize_value(k, v) for k, v in updates.items()}
        changed = any(self._state.get(k) != v for k, v in normalized.items())
        if normalized:
            self._state.update(normalized)
        return dict(self._state), changed

    def sync_from_config(
        self, config: RuntimeConfig, *, preserve_threads: bool = False, lock_threads: bool = False
    ) -> tuple[dict[str, object], bool]:
        updates: dict[str, object] = {k: getattr(config, k) for k in _SYNC_CONFIG_FIELDS}
        if not (preserve_threads or lock_threads):
            updates["threads"] = config.threads
        return self.update(lock_threads=lock_threads, **updates)
