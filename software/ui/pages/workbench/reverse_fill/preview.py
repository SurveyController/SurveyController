from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import threading
import time
from typing import TYPE_CHECKING, TypedDict

from PySide6.QtCore import QObject, Signal
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.reverse_fill.schema import ReverseFillSpec
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.reverse_fill.validation import (
    ReverseFillValidationCancelled,
    build_reverse_fill_spec,
)
from software.providers.common import SURVEY_PROVIDER_WJX
from software.ui.pages.workbench.reverse_fill.logic import actionable_issue_question_nums

if TYPE_CHECKING:
    from .page import ReverseFillPage


class PreviewPayload(TypedDict):
    source_path: str
    survey_provider: str
    questions_info: list[SurveyQuestionMeta]
    question_entries: list[QuestionEntry]
    selected_format: str
    start_row: int
    target_num: int


class PreviewDispatcher(QObject):
    finished = Signal(int, object, str, bool)
    progress = Signal(int, str, int, int)


class PreviewCancellation:
    def __init__(self) -> None:
        self._event: threading.Event | None = None

    def begin(self) -> threading.Event:
        event = threading.Event()
        self._event = event
        return event

    def cancel_current(self) -> bool:
        event = self._event
        if event is None:
            return False
        event.set()
        return True

    def finish(self) -> None:
        self._event = None


def _build_preview(
    ticket: int,
    payload: PreviewPayload,
    cancellation_event: threading.Event,
    dispatcher: PreviewDispatcher,
) -> ReverseFillSpec | None:
    last_progress_at = 0.0
    last_stage = ""

    def report_progress(stage: str, current: int, total: int) -> None:
        nonlocal last_progress_at, last_stage
        now = time.monotonic()
        if stage == last_stage and current != total and now - last_progress_at < 0.15:
            return
        last_progress_at = now
        last_stage = stage
        try:
            dispatcher.progress.emit(ticket, stage, current, total)
        except RuntimeError:
            return

    try:
        return build_reverse_fill_spec(
            **payload,
            progress_callback=report_progress,
            cancellation_check=cancellation_event.is_set,
        )
    except ReverseFillValidationCancelled:
        return None


def _publish_preview_result(
    dispatcher: PreviewDispatcher,
    ticket: int,
    future: concurrent.futures.Future[ReverseFillSpec | None],
) -> None:
    spec = None
    error = ""
    cancelled = False
    try:
        spec = future.result()
        cancelled = spec is None
    except concurrent.futures.CancelledError:
        cancelled = True
    except Exception as exc:
        error = str(exc)
    try:
        dispatcher.finished.emit(ticket, spec, error, cancelled)
    except RuntimeError:
        return


def _start_preview(page: ReverseFillPage, ticket: int, payload: PreviewPayload) -> None:
    page._preview_in_flight = True
    page._preview_cancel_requested = False
    page._preview_stage = "reading"
    page.workspace_panel.show_loading_state(str(payload.get("source_path") or ""))
    page._sync_start_button_state()
    cancellation_event = page._preview_cancellation.begin()
    dispatcher = page._preview_dispatcher
    try:
        future = page.controller.submit_ui_task(
            f"reverse-fill-preview-{ticket}",
            lambda: asyncio.to_thread(
                _build_preview,
                ticket,
                payload,
                cancellation_event,
                dispatcher,
            ),
        )
    except Exception as exc:
        page._preview_cancellation.finish()
        preview_ready(page, ticket, None, str(exc), False)
        return
    future.add_done_callback(lambda done: _publish_preview_result(dispatcher, ticket, done))


def cancel_preview(page: ReverseFillPage) -> None:
    if not page._preview_in_flight or not page._preview_cancellation.cancel_current():
        return
    page._preview_cancel_requested = True
    page._preview_pending = None
    page.workspace_panel.set_cancelling_state(str(getattr(page, "_preview_stage", "") or ""))


def preview_progress(
    page: ReverseFillPage, ticket: int, stage: str, current: int, total: int
) -> None:
    if (
        ticket != page._preview_generation
        or page._preview_cancel_requested
        or not page._preview_in_flight
    ):
        return
    page._preview_stage = stage
    page.workspace_panel.update_loading_progress(stage, current, total)


def preview_ready(
    page: ReverseFillPage,
    ticket: int,
    spec: ReverseFillSpec | None,
    error: str,
    cancelled: bool,
) -> None:
    page._preview_in_flight = False
    page._preview_cancellation.finish()
    if ticket == page._preview_generation:
        source_path = str(getattr(page, "_source_path", "") or "").strip()
        if cancelled or page._preview_cancel_requested:
            page._last_spec = None
            page._last_error = ""
            page._issue_question_nums = []
            page.workspace_panel.show_error_state(
                "预检已取消",
                "你可以重新选择 Excel 文件或返回修改设置",
                source_path,
                cancelled=True,
            )
        elif error:
            page._last_spec = None
            page._last_error = error
            page._issue_question_nums = []
            page.workspace_panel.show_error_state(
                "无法读取 Excel 文件",
                error,
                source_path,
                cancelled=False,
            )
        elif spec is not None:
            page._last_spec = spec
            page._last_error = ""
            page._issue_question_nums = actionable_issue_question_nums(spec)
            page.workspace_panel.show_result_state(
                spec,
                source_path,
                display_numbers={q.num: q.display_num or q.num for q in page._questions_info},
            )
        else:
            page._last_spec = None
            page._last_error = "预检未返回结果，请重新选择 Excel 文件后重试"
            page._issue_question_nums = []
            page.workspace_panel.show_error_state(
                "没有预检结果",
                page._last_error,
                source_path,
                cancelled=False,
            )
        page._preview_cancel_requested = False

    page._sync_start_button_state()

    pending = page._preview_pending
    page._preview_pending = None
    if pending is not None and pending[0] == page._preview_generation:
        _start_preview(page, pending[0], pending[1])


def refresh_preview(page: ReverseFillPage) -> None:
    page._preview_generation += 1
    ticket = page._preview_generation
    page._preview_pending = None
    page._preview_cancel_requested = False
    page._preview_cancellation.cancel_current()
    page._last_spec = None
    page._last_error = ""
    page._issue_question_nums = []

    source_path = str(getattr(page, "_source_path", "") or "").strip()
    context_ready = page._context_ready()
    page.entry_panel.set_ready_survey(
        context_ready,
        str(getattr(page, "_survey_title", "") or ""),
        len(getattr(page, "_questions_info", []) or []),
    )
    page._sync_start_button_state()

    if not context_ready:
        page.workspace_panel.show_empty_state()
        if page.main_stack.currentWidget() is page.workspace_panel:
            page.return_to_entry_step()
        return

    if not source_path:
        page.workspace_panel.show_empty_state()
        return

    payload: PreviewPayload = {
        "source_path": source_path,
        "survey_provider": page._survey_provider or SURVEY_PROVIDER_WJX,
        "questions_info": copy.deepcopy(page._questions_info),
        "question_entries": copy.deepcopy(page._question_entries),
        "selected_format": page._selected_format(),
        "start_row": max(1, int(page._start_row_value or 1)),
        "target_num": 0,
    }
    if page._preview_in_flight:
        page._preview_pending = (ticket, payload)
        page.workspace_panel.show_loading_state(source_path)
        return
    _start_preview(page, ticket, payload)


__all__ = [
    "PreviewCancellation",
    "PreviewDispatcher",
    "cancel_preview",
    "preview_progress",
    "preview_ready",
    "refresh_preview",
]
