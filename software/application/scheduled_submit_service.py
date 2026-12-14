from __future__ import annotations

import copy
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TypedDict

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta
from surveycore.providers.errors import SurveyNotOpenError, SurveyProviderStatusError

from software.application.events import ApplicationEvent, dispatch_once, event_payload
from software.application.models import (
    RuntimeScheduledState,
    RuntimeSnapshot,
    RuntimeTerminalStop,
    SurveySnapshot,
)
from software.application.ports import RuntimeEnginePort
from software.application.run_state_store import RunStateStore
from software.core.config.schema import RuntimeConfig
from software.core.engine.failure_reason import FailureReason
from software.core.scheduled_ai_review import (
    ScheduledAIReviewResult,
    apply_ai_review_to_entries_and_report,
    review_scheduled_prefill,
)
from software.core.scheduled_prefill import (
    ScheduledPrefillMatchReport,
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
    total = max(0, round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours > 0 else f"{minutes:02d}:{secs:02d}"


def _parse_opens_at(raw: datetime | str | None) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=_BEIJING_TIME)
    if not (text := str(raw or "").strip()):
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=_BEIJING_TIME)


def _scheduled_block(
    *,
    active: bool,
    stage: str = "",
    status_text: str = "",
    opens_at: str = "",
    remaining_seconds: float = 0.0,
) -> RuntimeScheduledState:
    return {
        "active": active,
        "opens_at": opens_at,
        "remaining_seconds": remaining_seconds,
        "stage": stage,
        "status_text": status_text,
    }


def _ready_survey_patch(
    *,
    url: str,
    provider: str,
    survey_title: str,
    questions_info: list[SurveyQuestionMeta],
    entries: list[QuestionEntry],
) -> SurveySnapshot:
    return {
        "phase": "ready",
        "url": url,
        "survey_provider": provider,
        "allow_weixin": True,
        "survey_title": survey_title,
        "questions_info": list(questions_info),
        "question_entries": list(entries),
        "parse_error": "",
        "error_code": "",
        "scheduled_opens_at": "",
        "scheduled_server_offset_seconds": 0.0,
    }


def _scheduled_runtime_patch(
    *,
    phase: str,
    running: bool,
    active: bool,
    stage: str = "",
    status_text: str = "",
    opens_at: str = "",
    remaining_seconds: float = 0.0,
    paused: bool | None = None,
    stopping: bool | None = None,
    terminal_stop: RuntimeTerminalStop | None = None,
    extra: RuntimeSnapshot | None = None,
) -> RuntimeSnapshot:
    patch: RuntimeSnapshot = {
        "phase": phase,
        "running": running,
        "scheduled": _scheduled_block(
            active=active,
            stage=stage,
            status_text=status_text,
            opens_at=opens_at,
            remaining_seconds=remaining_seconds,
        ),
    }
    if paused is not None:
        patch["paused"] = paused
    if stopping is not None:
        patch["stopping"] = stopping
    if terminal_stop is not None:
        patch["terminal_stop"] = terminal_stop
    if extra:
        patch.update(extra)
    return patch


@dataclass(frozen=True)
class _PendingCompletion:
    generation: int
    url: str
    survey_title: str
    definition: SurveyDefinition
    questions_info: list[SurveyQuestionMeta]
    entries: list[QuestionEntry]
    rules: list[dict[str, str]]
    report: ScheduledPrefillMatchReport
    base_config: RuntimeConfig
    opened_at_mono: float


class PendingCompletionSnapshot(TypedDict):
    generation: int
    url: str
    survey_title: str
    questions_info: list[SurveyQuestionMeta]
    entries: list[QuestionEntry]
    report: ScheduledPrefillMatchReport
    opened_at_mono: float


class ScheduledSubmitService:
    """定时等待问卷星开放，并在开放瞬间自动解析、匹配预填内容并单次提交。"""

    def __init__(
        self,
        *,
        async_engine_client: RuntimeEnginePort,
        state_store: RunStateStore,
        start_run_callback: Callable[[RuntimeConfig], None],
        emit_event: Callable[[ApplicationEvent], None],
        dispatch_async: Callable[[Callable[[], None]], None],
        lead_probe_seconds: float = _DEFAULT_LEAD_PROBE_SECONDS,
        probe_interval_seconds: float = _DEFAULT_PROBE_INTERVAL_SECONDS,
        probe_timeout_after_open_seconds: float = _DEFAULT_PROBE_TIMEOUT_AFTER_OPEN_SECONDS,
        wait_tick_seconds: float = _DEFAULT_WAIT_TICK_SECONDS,
        ai_reviewer: Callable[..., ScheduledAIReviewResult] | None = None,
    ) -> None:
        self._async_engine_client = async_engine_client
        self._state_store = state_store
        self._start_run_callback = start_run_callback
        self._emit_event = emit_event
        self._dispatch_async = dispatch_async
        self._ai_reviewer = ai_reviewer or review_scheduled_prefill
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
        self._pending_completion: _PendingCompletion | None = None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def get_pending_manual_completion(self) -> PendingCompletionSnapshot | None:
        with self._lock:
            if not self._active or self._pending_completion is None:
                return None
            p = self._pending_completion
            return {
                "generation": p.generation,
                "url": p.url,
                "survey_title": p.survey_title,
                "questions_info": copy.deepcopy(p.questions_info),
                "entries": copy.deepcopy(p.entries),
                "report": p.report,
                "opened_at_mono": p.opened_at_mono,
            }

    def submit_manual_completion(
        self, updated_entries: Sequence[QuestionEntry], *, skip_answer_duration: bool = False
    ) -> bool:
        with self._lock:
            if self._closed or not self._active or self._pending_completion is None:
                return False
            pending = self._pending_completion
            generation = pending.generation
            if generation != self._generation or self._submitted_generation == generation:
                return False
            self._pending_completion = None
            stop_event = self._stop_event

        merged = {
            q_num: copy.deepcopy(e)
            for e in updated_entries
            if (q_num := int(e.question_num or 0)) > 0
        }
        final_entries = [
            merged.get(int(e.question_num or 0)) or copy.deepcopy(e) for e in pending.entries
        ]
        duration_override: tuple[int, int] | None = (0, 0) if skip_answer_duration else None
        if (
            duration_override is None
            and isinstance(raw_dur := pending.base_config.answer_duration, (list, tuple))
            and len(raw_dur) >= 2
        ):
            elapsed = int(max(0.0, time.monotonic() - pending.opened_at_mono))
            low = max(0, int(raw_dur[0]) - elapsed)
            duration_override = (low, max(low, int(raw_dur[1]) - elapsed))
        try:
            submit_cfg = build_scheduled_submit_config(
                pending.base_config,
                url=pending.url,
                definition=pending.definition,
                questions_info=pending.questions_info,
                question_entries=final_entries,
                rules=pending.rules,
                answer_duration_override=duration_override,
            )
        except Exception as exc:
            logging.exception("定时预约手动补全构建提交配置失败")
            self._fail(generation, f"构建提交配置失败：{exc}")
            return False

        total = len(final_entries)
        self._handoff_submit(
            generation=generation,
            url=pending.url,
            questions_info=pending.questions_info,
            entries=final_entries,
            submit_cfg=submit_cfg,
            status_text=f"已完成手动补全（{total}/{total} 题），正在提交...",
            stop_event=stop_event,
        )
        return True

    def start(
        self,
        *,
        url: str,
        opens_at: datetime | str | None,
        server_offset_seconds: float,
        rules: Sequence[Mapping[str, str]],
        base_config: RuntimeConfig,
    ) -> bool:
        if not (normalized_url := normalize_survey_parse_url(url)):
            return False
        target_opens_at = _parse_opens_at(opens_at)
        normalized_rules = normalize_scheduled_prefill_rules(rules)
        offset = float(server_offset_seconds or 0.0)

        with self._lock:
            if self._closed or self._active:
                logging.warning("已有定时预约任务在运行，忽略重复启动")
                return False
            self._generation += 1
            generation = self._generation
            self._active = True
            self._submitted_generation = None
            self._pending_completion = None
            stop_event = threading.Event()
            self._stop_event = stop_event
            worker = threading.Thread(
                target=self._run_loop,
                kwargs={
                    "generation": generation,
                    "url": normalized_url,
                    "opens_at": target_opens_at,
                    "server_offset_seconds": offset,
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
            _scheduled_runtime_patch(
                phase="scheduled_waiting",
                running=True,
                paused=False,
                stopping=False,
                active=True,
                opens_at=opens_at_iso,
                remaining_seconds=self._remaining_seconds(target_opens_at, offset),
                stage="waiting",
                status_text=self._format_waiting_status(target_opens_at, offset),
                terminal_stop={"category": "", "failure_reason": "", "message": ""},
                extra={
                    "progress": {
                        "current": 0,
                        "target": 1,
                        "consecutive_failures": 0,
                        "device_quota_fail_count": 0,
                    },
                    "initialization": {"active": False, "stage": ""},
                },
            ),
            generation=generation,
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
            self._pending_completion = None
            self._generation += 1
            self._stop_event.set()
        if emit_stopped and not self._closed:
            self._dispatch_runtime_patch(
                _scheduled_runtime_patch(
                    phase="finished",
                    running=False,
                    paused=False,
                    stopping=False,
                    active=False,
                    terminal_stop={
                        "category": "user_stopped",
                        "failure_reason": FailureReason.USER_STOPPED.value,
                        "message": "已取消定时预约等待",
                    },
                )
            )
        logging.info("已取消定时预约自动提交任务")
        return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._active = False
            self._pending_completion = None
            self._generation += 1
            self._stop_event.set()

    def _estimated_server_now(self, server_offset_seconds: float) -> datetime:
        return datetime.now(_BEIJING_TIME) + timedelta(seconds=server_offset_seconds)

    def _remaining_seconds(self, opens_at: datetime | None, server_offset_seconds: float) -> float:
        return (
            0.0
            if opens_at is None
            else max(
                0.0, (opens_at - self._estimated_server_now(server_offset_seconds)).total_seconds()
            )
        )

    def _overdue_seconds(self, opens_at: datetime | None, server_offset_seconds: float) -> float:
        return (
            0.0
            if opens_at is None
            else max(
                0.0, (self._estimated_server_now(server_offset_seconds) - opens_at).total_seconds()
            )
        )

    def _format_waiting_status(
        self, opens_at: datetime | None, server_offset_seconds: float
    ) -> str:
        return (
            "等待开放..."
            if opens_at is None
            else f"距离开放 {format_countdown(self._remaining_seconds(opens_at, server_offset_seconds))}"
        )

    def _dispatch_runtime_patch(
        self, patch: RuntimeSnapshot, *, generation: int | None = None
    ) -> None:
        def _apply() -> None:
            with self._lock:
                if self._closed or (generation is not None and generation != self._generation):
                    return
            self._state_store.apply_runtime_patch(patch)

        dispatch_once(self._dispatch_async, _apply)

    def _fail(self, generation: int, detail: str) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._active = False
        message = str(detail or "定时预约自动提交失败")
        logging.warning("定时预约自动提交中止：%s", message)

        def _apply_failure() -> None:
            with self._lock:
                if self._closed or generation != self._generation:
                    return
            self._state_store.apply_runtime_patch(
                _scheduled_runtime_patch(
                    phase="failed",
                    running=False,
                    paused=False,
                    stopping=False,
                    active=False,
                    stage="failed",
                    status_text=message,
                    terminal_stop={
                        "category": "scheduled_submit_failed",
                        "failure_reason": "",
                        "message": message,
                    },
                )
            )
            self._emit_event(
                event_payload("run_failed", code="scheduled_submit_failed", detail=message)
            )

        dispatch_once(self._dispatch_async, _apply_failure)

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
        definition = self._wait_until_open(
            generation, url, opens_at, server_offset_seconds, stop_event
        )
        if stop_event.is_set() or definition is None:
            return
        try:
            questions_info, entries, report = apply_prefill_rules_to_survey(
                definition, rules, survey_url=url
            )
        except Exception as exc:
            logging.exception("定时预约匹配预填内容失败")
            self._fail(generation, f"自动匹配预填内容失败：{exc}")
            return

        self._log_matches(report)
        if base_config.scheduled_ai_review_enabled:
            if stop_event.is_set():
                return
            self._dispatch_runtime_patch(
                _scheduled_runtime_patch(
                    phase="scheduled_waiting",
                    running=True,
                    active=True,
                    stage="ai_reviewing",
                    status_text="问卷已开放，正在进行 AI 预填与复核...",
                ),
                generation=generation,
            )
            try:
                review = self._ai_reviewer(
                    survey_title=str(definition.title or base_config.survey_title or ""),
                    questions_info=questions_info,
                    entries=entries,
                    report=report,
                    rules=rules,
                    base_config=base_config,
                )
            except Exception as exc:
                logging.exception("定时预约 AI 预填与复核失败")
                self._fail(generation, f"AI 预填与复核失败，已中止自动提交：{exc}")
                return
            if stop_event.is_set():
                return
            report = apply_ai_review_to_entries_and_report(questions_info, entries, report, review)
            if not review.approved:
                logging.warning(
                    "定时预约 AI 复核未通过 | summary=%s | issues=%s",
                    review.summary,
                    [(i.question_num, i.reason) for i in review.issues],
                )
                detail = review.summary or "；".join(
                    f"第{i.question_num}题（{i.reason}）" for i in review.issues
                )
                self._fail(
                    generation, f"AI 复核未通过，已中止自动提交：{detail or '请检查预填结果'}"
                )
                return
            logging.info(
                "定时预约 AI 预填与复核通过 | summary=%s | answers=%s",
                review.summary or "全部复核通过",
                len(review.answers),
            )
        elif report.pending_items and base_config.scheduled_wait_manual_completion:
            self._request_completion(
                _PendingCompletion(
                    generation=generation,
                    url=url,
                    survey_title=str(definition.title or base_config.survey_title or ""),
                    definition=definition,
                    questions_info=questions_info,
                    entries=entries,
                    rules=rules,
                    report=report,
                    base_config=base_config,
                    opened_at_mono=time.monotonic(),
                ),
                stop_event,
            )
            return

        if report.failed_items:
            details = "；".join(
                f"第{item.question_num}题「{item.question_title or '未命名题目'}」（{item.error_detail}）"
                for item in report.failed_items
            )
            self._fail(generation, f"预填答案无法唯一匹配，已中止自动提交：{details}")
            return

        try:
            submit_cfg = build_scheduled_submit_config(
                base_config,
                url=url,
                definition=definition,
                questions_info=questions_info,
                question_entries=entries,
                rules=rules,
            )
        except Exception as exc:
            logging.exception("定时预约构建提交配置失败")
            self._fail(generation, f"自动匹配预填内容失败：{exc}")
            return

        self._handoff_submit(
            generation=generation,
            url=url,
            questions_info=questions_info,
            entries=entries,
            submit_cfg=submit_cfg,
            status_text=f"问卷已开放，已匹配 {report.matched_questions}/{report.total_questions} 题，正在提交...",
            stop_event=stop_event,
        )

    def _show_waiting(
        self, generation: int, opens_at: datetime | None, remaining: float, attempt: int
    ) -> None:
        self._dispatch_runtime_patch(
            _scheduled_runtime_patch(
                phase="scheduled_waiting",
                running=True,
                active=True,
                opens_at=opens_at.isoformat() if opens_at is not None else "",
                remaining_seconds=remaining,
                stage="probing" if attempt else "waiting",
                status_text=(
                    f"问卷即将开放，正在探测可作答状态（第 {attempt} 次）..."
                    if attempt
                    else f"距离开放 {format_countdown(remaining)}"
                ),
            ),
            generation=generation,
        )

    def _wait_until_open(
        self,
        generation: int,
        url: str,
        opens_at: datetime | None,
        server_offset_seconds: float,
        stop_event: threading.Event,
    ) -> SurveyDefinition | None:
        probe_started_at: float | None = None
        overdue_started_at: float | None = None
        probe_attempt = 0

        while not stop_event.is_set():
            remaining = self._remaining_seconds(opens_at, server_offset_seconds)
            if opens_at is not None and remaining > self._lead_probe_seconds:
                probe_started_at = overdue_started_at = None
                probe_attempt = 0
                self._show_waiting(generation, opens_at, remaining, 0)
                stop_event.wait(
                    min(self._wait_tick_seconds, max(0.05, remaining - self._lead_probe_seconds))
                )
                continue

            now_mono = time.monotonic()
            probe_started_at = probe_started_at or now_mono
            overdue_started_at = None if remaining > 0.0 else (overdue_started_at or now_mono)
            probe_attempt += 1
            self._show_waiting(generation, opens_at, remaining, probe_attempt)
            try:
                result = self._async_engine_client.parse_survey(url).result(timeout=15)
                if result.failure is not None:
                    raise result.failure.exception
                if result.definition is None:
                    raise RuntimeError("解析返回空问卷定义")
                return result.definition
            except SurveyNotOpenError as exc:
                previous_opens_at = opens_at
                if isinstance(refreshed := getattr(exc, "opens_at", None), datetime):
                    opens_at = _parse_opens_at(refreshed)
                if isinstance(
                    refreshed_offset := getattr(exc, "server_time_offset_seconds", None),
                    (int, float),
                ):
                    server_offset_seconds = float(refreshed_offset)
                remaining = self._remaining_seconds(opens_at, server_offset_seconds)
                if opens_at is not None and remaining > self._lead_probe_seconds:
                    logging.info(
                        "检测到问卷开放时间调整，回到等待状态 | opens_at=%s | remaining=%.1fs",
                        opens_at.isoformat(),
                        remaining,
                    )
                    probe_started_at = overdue_started_at = None
                    probe_attempt = 0
                    continue
                if remaining > 0.0:
                    if opens_at != previous_opens_at:
                        overdue_started_at = None
                    stop_event.wait(self._probe_interval_seconds)
                    continue
                overdue_started_at = overdue_started_at or time.monotonic()
                timeout_message = "超过预计开放时间仍未开放，已自动停止等待"
            except SurveyProviderStatusError as exc:
                self._fail(generation, f"问卷状态已变更，无法提交：{exc}")
                return None
            except Exception as exc:
                logging.warning("定时预约探测问卷异常（第 %s 次）：%s", probe_attempt, exc)
                timeout_message = f"探测问卷开放状态失败：{exc}"

            timeout_origin = (
                overdue_started_at if overdue_started_at is not None else probe_started_at
            )
            elapsed = max(
                time.monotonic() - timeout_origin,
                self._overdue_seconds(opens_at, server_offset_seconds),
            )
            if elapsed > self._probe_timeout_after_open_seconds:
                self._fail(generation, timeout_message)
                return None
            stop_event.wait(self._probe_interval_seconds)
        return None

    @staticmethod
    def _log_matches(report: ScheduledPrefillMatchReport) -> None:
        logging.info(
            "问卷已开放并完成内容匹配 | total=%s | matched=%s | unmatched=%s | failed=%s",
            report.total_questions,
            report.matched_questions,
            list(report.unmatched_question_nums),
            [item.question_num for item in report.failed_items],
        )
        for item in report.items:
            if item.matched:
                logging.info(
                    "  第%s题 -> 已命中预填规则（关键词：%s）", item.question_num, item.rule_keyword
                )
            elif item.error_detail:
                logging.warning(
                    "  第%s题 -> 预填规则匹配失败（关键词：%s，原因：%s）",
                    item.question_num,
                    item.rule_keyword,
                    item.error_detail,
                )
            else:
                logging.info("  第%s题 -> 未命中预填规则，使用默认填充", item.question_num)

    def _request_completion(self, pending: _PendingCompletion, stop_event: threading.Event) -> None:
        with self._lock:
            if self._closed or pending.generation != self._generation or stop_event.is_set():
                return
            self._pending_completion = pending
        pending_nums = [item.question_num for item in pending.report.pending_items]
        status_text = f"问卷已开放，还剩 {len(pending_nums)} 题待手动补全"
        logging.info(
            "问卷已开放但存在未匹配/歧义题目，暂停自动提交等待手动补全 | pending=%s", pending_nums
        )

        def _notify_manual_completion() -> None:
            with self._lock:
                if self._closed or self._pending_completion is not pending:
                    return
            self._state_store.apply_survey_patch(
                _ready_survey_patch(
                    url=pending.url,
                    provider=str(pending.definition.provider or "wjx"),
                    survey_title=pending.survey_title,
                    questions_info=pending.questions_info,
                    entries=pending.entries,
                )
            )
            self._state_store.apply_runtime_patch(
                _scheduled_runtime_patch(
                    phase="scheduled_waiting",
                    running=True,
                    paused=True,
                    stopping=False,
                    active=True,
                    stage="manual_completion",
                    status_text=status_text,
                )
            )
            self._emit_event(
                event_payload(
                    "scheduled_manual_completion_required",
                    generation=pending.generation,
                    url=pending.url,
                    survey_title=pending.survey_title,
                    total_questions=pending.report.total_questions,
                    matched_questions=pending.report.matched_questions,
                    pending_count=len(pending_nums),
                    pending_question_nums=pending_nums,
                )
            )

        dispatch_once(self._dispatch_async, _notify_manual_completion)

    def _can_handoff(self, generation: int, stop_event: threading.Event) -> bool:
        return not (
            self._closed
            or generation != self._generation
            or stop_event.is_set()
            or self._submitted_generation == generation
        )

    def _handoff_submit(
        self,
        *,
        generation: int,
        url: str,
        questions_info: list[SurveyQuestionMeta],
        entries: list[QuestionEntry],
        submit_cfg: RuntimeConfig,
        status_text: str,
        stop_event: threading.Event,
    ) -> None:
        with self._lock:
            if not self._can_handoff(generation, stop_event):
                return

        def _handoff_to_run_service() -> None:
            with self._lock:
                if not self._can_handoff(generation, stop_event):
                    return
                self._submitted_generation = generation
                self._active = False
                self._pending_completion = None
            self._state_store.apply_survey_patch(
                _ready_survey_patch(
                    url=url,
                    provider=submit_cfg.survey_provider,
                    survey_title=submit_cfg.survey_title,
                    questions_info=questions_info,
                    entries=entries,
                )
            )
            self._state_store.apply_runtime_patch(
                {
                    "paused": False,
                    "scheduled": _scheduled_block(
                        active=False, stage="submitting", status_text=status_text
                    ),
                }
            )
            self._start_run_callback(submit_cfg)

        dispatch_once(self._dispatch_async, _handoff_to_run_service)


__all__ = ["ScheduledSubmitService", "format_countdown"]
