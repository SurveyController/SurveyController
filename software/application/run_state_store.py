from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import cast

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.application.models import RuntimeSnapshot, SurveySnapshot
from software.application.runtime_settings_state import RuntimeSettingsState
from software.core.config.codec import _clone_plain, clone_question_entries, clone_questions_info
from software.core.config.schema import RuntimeConfig
from software.providers.common import (
    detect_survey_provider,
    normalize_survey_parse_url,
    normalize_survey_provider,
)


def _clone_survey_snapshot(snapshot: SurveySnapshot) -> SurveySnapshot:
    cloned = snapshot.copy()
    provider = normalize_survey_provider(cloned.get("survey_provider"), default="wjx")
    cloned["questions_info"] = clone_questions_info(
        cloned.get("questions_info"), default_provider=provider
    )
    cloned["question_entries"] = clone_question_entries(cloned.get("question_entries"))
    return cloned


def _deep_merge(base: Mapping[str, object], patch: Mapping[str, object]) -> dict[str, object]:
    merged = dict(base)
    for key, value in patch.items():
        current = merged.get(key)
        merged[key] = (
            _deep_merge(current, value)
            if isinstance(current, dict) and isinstance(value, dict)
            else value
        )
    return merged


@dataclass
class RunLifecycleState:
    running: bool = False
    paused: bool = False
    stopping: bool = False
    starting: bool = False
    initializing: bool = False
    pause_reason: str = ""
    pause_reason_code: str = ""

    def pause(self, reason: str, reason_code: str) -> None:
        self.paused = True
        self.pause_reason = reason
        self.pause_reason_code = reason_code

    def resume(self) -> None:
        self.paused = False
        self.pause_reason = ""
        self.pause_reason_code = ""


class RunStateStore:
    def __init__(
        self,
        *,
        on_runtime_snapshot_changed: Callable[[RuntimeSnapshot], None] | None = None,
        on_survey_snapshot_changed: Callable[[SurveySnapshot], None] | None = None,
    ) -> None:
        self._runtime_settings_state = RuntimeSettingsState()
        self.lifecycle = RunLifecycleState()
        self._runtime_snapshot = self._build_runtime_snapshot()
        self._survey_snapshot = self._build_survey_snapshot()
        self._on_runtime_snapshot_changed = on_runtime_snapshot_changed
        self._on_survey_snapshot_changed = on_survey_snapshot_changed

    @staticmethod
    def _build_runtime_snapshot() -> RuntimeSnapshot:
        settings_state = {**RuntimeSettingsState.DEFAULTS}
        return {
            "phase": "idle",
            "running": False,
            "paused": False,
            "stopping": False,
            "progress": {
                "current": 0,
                "target": 0,
                "consecutive_failures": 0,
                "device_quota_fail_count": 0,
            },
            "threads": {"rows": [], "num_threads": 0, "per_thread_target": 0},
            "initialization": {"active": False, "stage": ""},
            "scheduled": {
                "active": False,
                "opens_at": "",
                "remaining_seconds": 0.0,
                "stage": "",
                "status_text": "",
            },
            "settings": dict(settings_state),
            "random_ip": {
                "enabled": bool(settings_state["random_ip_enabled"]),
                "loading": False,
                "loading_stage": "",
                "used_quota": 0.0,
                "total_quota": 0.0,
                "custom_api": False,
            },
            "terminal_stop": {"category": "", "failure_reason": "", "message": ""},
        }

    @staticmethod
    def _build_survey_snapshot() -> SurveySnapshot:
        return {
            "phase": "idle",
            "url": "",
            "survey_title": "",
            "survey_provider": "wjx",
            "allow_weixin": None,
            "questions_info": [],
            "question_entries": [],
            "parse_error": "",
            "error_code": "",
            "has_question_entries": False,
            "scheduled_opens_at": "",
            "scheduled_server_offset_seconds": 0.0,
        }

    def get_runtime_snapshot(self) -> RuntimeSnapshot:
        return cast(RuntimeSnapshot, _clone_plain(self._runtime_snapshot))

    def get_survey_snapshot(self) -> SurveySnapshot:
        return _clone_survey_snapshot(self._survey_snapshot)

    def update_runtime_settings(
        self, *, emit: bool = True, lock_threads: bool = False, **updates: object
    ) -> dict[str, object]:
        state, changed = self._runtime_settings_state.update(lock_threads=lock_threads, **updates)
        return self._publish_settings(state, emit=emit and changed)

    def sync_runtime_settings_from_config(
        self, config: RuntimeConfig, *, emit: bool = True, lock_threads: bool = False
    ) -> dict[str, object]:
        state, changed = self._runtime_settings_state.sync_from_config(
            config, lock_threads=lock_threads
        )
        return self._publish_settings(state, emit=emit and changed)

    def _publish_settings(self, state: dict[str, object], *, emit: bool) -> dict[str, object]:
        patch = {
            "settings": dict(state),
            "random_ip": {"enabled": bool(state.get("random_ip_enabled", False))},
        }
        self._set_runtime_snapshot(
            cast(RuntimeSnapshot, _deep_merge(self._runtime_snapshot, _clone_plain(dict(patch)))),
            emit=emit,
        )
        return dict(state)

    def apply_runtime_patch(self, patch: RuntimeSnapshot, *, emit: bool = True) -> RuntimeSnapshot:
        snapshot = cast(
            RuntimeSnapshot, _deep_merge(self._runtime_snapshot, _clone_plain(dict(patch)))
        )
        self._set_runtime_snapshot(snapshot, emit=emit)
        return self.get_runtime_snapshot()

    def apply_survey_patch(self, patch: SurveySnapshot, *, emit: bool = True) -> SurveySnapshot:
        normalized_patch = patch.copy()
        if "questions_info" in normalized_patch:
            normalized_patch["questions_info"] = clone_questions_info(
                normalized_patch.get("questions_info"),
                default_provider=normalize_survey_provider(
                    normalized_patch.get(
                        "survey_provider", self._survey_snapshot.get("survey_provider")
                    ),
                    default="wjx",
                ),
            )
        if "question_entries" in normalized_patch:
            normalized_patch["question_entries"] = clone_question_entries(
                normalized_patch.get("question_entries")
            )
        snapshot = cast(SurveySnapshot, _deep_merge(self._survey_snapshot, normalized_patch))
        snapshot["has_question_entries"] = bool(snapshot.get("question_entries"))
        self._set_survey_snapshot(snapshot, emit=emit)
        return self.get_survey_snapshot()

    def reset_survey(self, *, url: str, phase: str, error_code: str = "") -> None:
        snapshot = self._build_survey_snapshot()
        snapshot.update(
            url=url, phase=phase, error_code=error_code, survey_provider=detect_survey_provider(url)
        )
        self._set_survey_snapshot(snapshot, emit=True)

    def hydrate_from_config(self, config: RuntimeConfig, *, emit: bool = True) -> None:
        self.sync_runtime_settings_from_config(config, emit=emit)
        normalized_url = normalize_survey_parse_url(config.url)
        provider = normalize_survey_provider(
            config.survey_provider, default=detect_survey_provider(normalized_url)
        )
        self.apply_survey_patch(
            {
                "phase": "ready" if list(config.question_entries or []) else "idle",
                "url": normalized_url,
                "survey_title": str(config.survey_title or ""),
                "survey_provider": provider,
                "allow_weixin": config.allow_weixin,
                "questions_info": list(config.questions_info or []),
                "question_entries": list(config.question_entries or []),
                "parse_error": "",
                "error_code": "",
                "scheduled_opens_at": "",
                "scheduled_server_offset_seconds": 0.0,
            },
            emit=False,
        )
        if emit:
            self._emit_survey_snapshot()

    def replace_question_entries(
        self,
        entries: Iterable[QuestionEntry],
        *,
        questions_info: Iterable[SurveyQuestionMeta] | None = None,
        emit: bool = True,
    ) -> SurveySnapshot:
        patch: SurveySnapshot = {"question_entries": list(entries or [])}
        if questions_info is not None:
            patch["questions_info"] = list(questions_info or [])
        return self.apply_survey_patch(patch, emit=emit)

    def _set_runtime_snapshot(self, snapshot: RuntimeSnapshot, *, emit: bool) -> None:
        if snapshot != self._runtime_snapshot:
            self._runtime_snapshot = snapshot
            if emit:
                self._emit_runtime_snapshot()

    def _set_survey_snapshot(self, snapshot: SurveySnapshot, *, emit: bool) -> None:
        if snapshot != self._survey_snapshot:
            self._survey_snapshot = snapshot
            if emit:
                self._emit_survey_snapshot()

    def _emit_runtime_snapshot(self) -> None:
        if callable(self._on_runtime_snapshot_changed):
            self._on_runtime_snapshot_changed(self.get_runtime_snapshot())

    def _emit_survey_snapshot(self) -> None:
        if callable(self._on_survey_snapshot_changed):
            self._on_survey_snapshot_changed(self.get_survey_snapshot())


__all__ = ["RunStateStore"]
