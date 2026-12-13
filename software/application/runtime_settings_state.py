from __future__ import annotations

from typing import Any, ClassVar

from software.core.config.answer_datetime_window import normalize_answer_datetime_window
from software.core.config.codec import (
    DEFAULT_ANSWER_DURATION_RANGE_SECONDS,
    normalize_answer_duration_range,
    normalize_bool,
    normalize_submit_interval,
)
from software.core.config.schema import RuntimeConfig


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
    def normalize_value(key: str, value: Any) -> Any:
        if key in {"target", "threads"}:
            return max(1, int(value or 1))
        if key in {"random_ip_enabled"}:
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
        self,
        *,
        lock_threads: bool = False,
        **updates: object,
    ) -> tuple[dict[str, object], bool]:
        if lock_threads and "threads" in updates:
            updates = dict(updates)
            updates.pop("threads", None)
        normalized: dict[str, object] = {}
        changed = False
        for key, value in updates.items():
            normalized_value = self.normalize_value(key, value)
            normalized[key] = normalized_value
            if self._state.get(key) != normalized_value:
                changed = True
        if normalized:
            self._state.update(normalized)
        return dict(self._state), changed

    def sync_from_config(
        self,
        config: RuntimeConfig,
        *,
        preserve_threads: bool = False,
        lock_threads: bool = False,
    ) -> tuple[dict[str, object], bool]:
        updates: dict[str, object] = {
            "target": config.target,
            "random_ip_enabled": config.random_ip_enabled,
            "survey_provider": config.survey_provider,
            "proxy_source": config.proxy_source,
            "submit_interval": config.submit_interval,
            "answer_duration": config.answer_duration,
            "answer_datetime_window": config.answer_datetime_window,
        }
        if not (preserve_threads or lock_threads):
            updates["threads"] = config.threads
        return self.update(lock_threads=lock_threads, **updates)
