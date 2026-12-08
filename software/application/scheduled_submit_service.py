from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from surveycore.providers.errors import SurveyNotOpenError, SurveyProviderStatusError

from software.application.events import ApplicationEvent, event_payload
from software.application.ports import RuntimeEnginePort
from software.application.run_state_store import RunStateStore
from software.core.config.schema import RuntimeConfig
from software.core.engine.failure_reason import FailureReason
from software.core.scheduled_prefill import (
    apply_prefill_rules_to_survey,
    build_scheduled_submit_config,
    normalize_scheduled_prefill_rules,
)
from software.providers.common import normalize_survey_parse_url

_BEIJING_TIME = timezone(timedelta(hours=8))
_DEFAULT_LEAD_PROBE_SECONDS = 1.5
_DEFAULT_PROBE_INTERVAL_SECONDS = 0.4
_DEFAULT_PROBE_TIMEOUT_AFTER_OPEN_SECONDS = 120.0
_DEFAULT_WAIT_TICK_SECONDS = 0.5


def format_countdown(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _parse_opens_at(raw: datetime | str | None) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=_BEIJING_TIME)
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=_BEIJING_TIME)


class ScheduledSubmitService:
    """定时等待问卷星开放，并在开放瞬间自动解析、匹配预填内容并单次提交。"""

    def __init__(
        self,
        *,
        async_engine_client: RuntimeEnginePort,
        state_store: RunStateStore,
        start_run_callback: Callable[[RuntimeConfig], None],
        emit_event: Callable[[ApplicationEvent], Any],
        dispatch_async: Callable[[Callable[[], Any]], None],
        lead_probe_seconds: float = _DEFAULT_LEAD_PROBE_SECONDS,
        probe_interval_seconds: float = _DEFAULT_PROBE_INTERVAL_SECONDS,
        probe_timeout_after_open_seconds: float = _DEFAULT_PROBE_TIMEOUT_AFTER_OPEN_SECONDS,
        wait_tick_seconds: float = _DEFAULT_WAIT_TICK_SECONDS,
    ) -> None:
        self._async_engine_client = async_engine_client
        self._state_store = state_store
        self._start_run_callback = start_run_callback
        self._emit_event = emit_event
        self._dispatch_async = dispatch_async
        self._lead_probe_seconds = max(0.0, float(lead_probe_seconds))
        self._probe_interval_seconds = max(0.05, float(probe_interval_seconds))
        self._probe_timeout_after_open_seconds = max(5.0, float(probe_timeout_after_open_seconds))
        self._wait_tick_seconds = max(0.05, float(wait_tick_seconds))

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._active = False
        self._closed = False
        self._submitted_generation: int | None = None
        self._generation = 0

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def start(
        self,
        *,
        url: str,
        opens_at: datetime | str | None,
        server_offset_seconds: float,
        rules: Sequence[Mapping[str, Any]],
        base_config: RuntimeConfig,
    ) -> bool:
        normalized_url = normalize_survey_parse_url(url)
        if not normalized_url:
            return False
        target_opens_at = _parse_opens_at(opens_at)
        normalized_rules = normalize_scheduled_prefill_rules(rules)

        with self._lock:
            if self._closed or self._active:
                logging.warning("已有定时预约任务在运行，忽略重复启动")
                return False
            self._generation += 1
            generation = self._generation
            self._active = True
            self._submitted_generation = None
            stop_event = threading.Event()
            self._stop_event = stop_event
            worker = threading.Thread(
                target=self._run_loop,
                kwargs={
                    "generation": generation,
                    "url": normalized_url,
                    "opens_at": target_opens_at,
                    "server_offset_seconds": float(server_offset_seconds or 0.0),
                    "rules": normalized_rules,
                    "base_config": base_config,
                    "stop_event": stop_event,
                },
                daemon=True,
                name="ScheduledSubmitWaiter",
            )
            self._worker = worker

        opens_at_iso = target_opens_at.isoformat() if target_opens_at is not None else ""
        self._dispatch_runtime_patch(
            {
                "phase": "scheduled_waiting",
                "running": True,
                "paused": False,
                "stopping": False,
                "progress": {
                    "current": 0,
                    "target": 1,
                    "consecutive_failures": 0,
                    "device_quota_fail_count": 0,
                },
                "initialization": {"active": False, "stage": ""},
                "scheduled": {
                    "active": True,
                    "opens_at": opens_at_iso,
                    "remaining_seconds": self._remaining_seconds(
                        target_opens_at, float(server_offset_seconds or 0.0)
                    ),
                    "stage": "waiting",
                    "status_text": self._format_waiting_status(
                        target_opens_at, float(server_offset_seconds or 0.0)
                    ),
                },
                "terminal_stop": {"category": "", "failure_reason": "", "message": ""},
            }
        )
        worker.start()
        logging.info(
            "已启动定时预约自动提交 | url=%r | opens_at=%s | rules=%s",
            normalized_url,
            opens_at_iso or "未知",
            len(normalized_rules),
        )
        return True

    def cancel(self, *, emit_stopped: bool = True) -> bool:
        with self._lock:
            if not self._active:
                return False
            self._active = False
            self._generation += 1
            self._stop_event.set()
        if emit_stopped and not self._closed:
            self._dispatch_runtime_patch(
                {
                    "phase": "finished",
                    "running": False,
                    "paused": False,
                    "stopping": False,
                    "scheduled": {
                        "active": False,
                        "opens_at": "",
                        "remaining_seconds": 0.0,
                        "stage": "",
                        "status_text": "",
                    },
                    "terminal_stop": {
                        "category": "user_stopped",
                        "failure_reason": FailureReason.USER_STOPPED.value,
                        "message": "已取消定时预约等待",
                    },
                }
            )
        logging.info("已取消定时预约自动提交任务")
        return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._active = False
            self._generation += 1
            self._stop_event.set()

    def _remaining_seconds(self, opens_at: datetime | None, server_offset_seconds: float) -> float:
        if opens_at is None:
            return 0.0
        estimated_server_now = datetime.now(_BEIJING_TIME) + timedelta(
            seconds=server_offset_seconds
        )
        return max(0.0, (opens_at - estimated_server_now).total_seconds())

    def _format_waiting_status(
        self, opens_at: datetime | None, server_offset_seconds: float
    ) -> str:
        if opens_at is None:
            return "等待开放..."
        remaining = self._remaining_seconds(opens_at, server_offset_seconds)
        return f"距离开放 {format_countdown(remaining)}"

    def _dispatch_runtime_patch(self, patch: dict[str, Any]) -> None:
        def _apply() -> None:
            if self._closed:
                return
            self._state_store.apply_runtime_patch(patch)

        try:
            self._dispatch_async(_apply)
        except Exception:
            logging.debug("派发定时预约状态更新失败", exc_info=True)
            _apply()

    def _fail(self, generation: int, detail: str) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._active = False
        message = str(detail or "定时预约自动提交失败")
        logging.warning("定时预约自动提交中止：%s", message)

        def _apply_failure() -> None:
            if self._closed:
                return
            self._state_store.apply_runtime_patch(
                {
                    "phase": "failed",
                    "running": False,
                    "paused": False,
                    "stopping": False,
                    "scheduled": {
                        "active": False,
                        "opens_at": "",
                        "remaining_seconds": 0.0,
                        "stage": "failed",
                        "status_text": message,
                    },
                    "terminal_stop": {
                        "category": "scheduled_submit_failed",
                        "failure_reason": "",
                        "message": message,
                    },
                }
            )
            self._emit_event(
                event_payload(
                    "run_failed",
                    code="scheduled_submit_failed",
                    detail=message,
                )
            )

        try:
            self._dispatch_async(_apply_failure)
        except Exception:
            _apply_failure()

    def _run_loop(
        self,
        *,
        generation: int,
        url: str,
        opens_at: datetime | None,
        server_offset_seconds: float,
        rules: list[dict[str, str]],
        base_config: RuntimeConfig,
        stop_event: threading.Event,
    ) -> None:
        opens_at_iso = opens_at.isoformat() if opens_at is not None else ""
        while not stop_event.is_set():
            remaining = self._remaining_seconds(opens_at, server_offset_seconds)
            if remaining <= self._lead_probe_seconds:
                break
            self._dispatch_runtime_patch(
                {
                    "phase": "scheduled_waiting",
                    "running": True,
                    "scheduled": {
                        "active": True,
                        "opens_at": opens_at_iso,
                        "remaining_seconds": remaining,
                        "stage": "waiting",
                        "status_text": self._format_waiting_status(opens_at, server_offset_seconds),
                    },
                }
            )
            sleep_for = min(
                self._wait_tick_seconds, max(0.05, remaining - self._lead_probe_seconds)
            )
            if stop_event.wait(sleep_for):
                return

        if stop_event.is_set():
            return

        probe_started_at = time.monotonic()
        probe_attempt = 0
        definition = None
        while not stop_event.is_set():
            probe_attempt += 1
            self._dispatch_runtime_patch(
                {
                    "phase": "scheduled_waiting",
                    "running": True,
                    "scheduled": {
                        "active": True,
                        "opens_at": opens_at_iso,
                        "remaining_seconds": self._remaining_seconds(
                            opens_at, server_offset_seconds
                        ),
                        "stage": "probing",
                        "status_text": f"问卷即将开放，正在探测可作答状态（第 {probe_attempt} 次）...",
                    },
                }
            )
            try:
                future = self._async_engine_client.parse_survey(url)
                result = future.result(timeout=15)
                if result.failure is not None:
                    raise result.failure.exception
                if result.definition is None:
                    raise RuntimeError("解析返回空问卷定义")
                definition = result.definition
                break
            except SurveyNotOpenError as exc:
                refreshed_opens_at = getattr(exc, "opens_at", None)
                if isinstance(refreshed_opens_at, datetime):
                    opens_at = refreshed_opens_at
                    opens_at_iso = opens_at.isoformat()
                refreshed_offset = getattr(exc, "server_time_offset_seconds", None)
                if isinstance(refreshed_offset, (int, float)):
                    server_offset_seconds = float(refreshed_offset)
                elapsed_after_open = time.monotonic() - probe_started_at
                if (
                    self._remaining_seconds(opens_at, server_offset_seconds) <= 0.0
                    and elapsed_after_open > self._probe_timeout_after_open_seconds
                ):
                    self._fail(generation, "超过预计开放时间仍未开放，已自动停止等待")
                    return
                if stop_event.wait(self._probe_interval_seconds):
                    return
            except SurveyProviderStatusError as exc:
                self._fail(generation, f"问卷状态已变更，无法提交：{exc}")
                return
            except Exception as exc:
                elapsed_after_open = time.monotonic() - probe_started_at
                logging.warning(
                    "定时预约探测问卷异常（第 %s 次）：%s",
                    probe_attempt,
                    exc,
                )
                if elapsed_after_open > self._probe_timeout_after_open_seconds:
                    self._fail(generation, f"探测问卷开放状态失败：{exc}")
                    return
                if stop_event.wait(self._probe_interval_seconds):
                    return

        if stop_event.is_set() or definition is None:
            return

        try:
            questions_info, entries, report = apply_prefill_rules_to_survey(
                definition,
                rules,
                survey_url=url,
            )
            submit_cfg = build_scheduled_submit_config(
                base_config,
                url=url,
                definition=definition,
                questions_info=questions_info,
                question_entries=entries,
                rules=rules,
            )
        except Exception as exc:
            logging.exception("定时预约匹配预填内容失败")
            self._fail(generation, f"自动匹配预填内容失败：{exc}")
            return

        logging.info(
            "问卷已开放并完成内容匹配 | total=%s | matched=%s | unmatched=%s",
            report.total_questions,
            report.matched_questions,
            list(report.unmatched_question_nums),
        )
        for item in report.items:
            if item.matched:
                logging.info(
                    "  第%s题 [%s] -> 规则「%s」=> %s",
                    item.question_num,
                    item.question_title,
                    item.rule_keyword,
                    item.applied_summary,
                )
            else:
                logging.info(
                    "  第%s题 [%s] -> 未命中预填规则，使用默认填充",
                    item.question_num,
                    item.question_title,
                )

        with self._lock:
            if (
                self._closed
                or generation != self._generation
                or stop_event.is_set()
                or self._submitted_generation == generation
            ):
                return
            self._submitted_generation = generation
            self._active = False

        def _handoff_to_run_service() -> None:
            if self._closed:
                return
            self._state_store.apply_survey_patch(
                {
                    "phase": "ready",
                    "url": url,
                    "survey_provider": submit_cfg.survey_provider,
                    "allow_weixin": True,
                    "survey_title": submit_cfg.survey_title,
                    "questions_info": list(questions_info),
                    "question_entries": list(entries),
                    "parse_error": "",
                    "error_code": "",
                    "scheduled_opens_at": "",
                    "scheduled_server_offset_seconds": 0.0,
                }
            )
            self._state_store.apply_runtime_patch(
                {
                    "scheduled": {
                        "active": False,
                        "opens_at": "",
                        "remaining_seconds": 0.0,
                        "stage": "submitting",
                        "status_text": (
                            f"问卷已开放，已匹配 {report.matched_questions}/{report.total_questions} 题，正在提交..."
                        ),
                    },
                }
            )
            self._start_run_callback(submit_cfg)

        try:
            self._dispatch_async(_handoff_to_run_service)
        except Exception:
            _handoff_to_run_service()


__all__ = ["ScheduledSubmitService", "format_countdown"]
