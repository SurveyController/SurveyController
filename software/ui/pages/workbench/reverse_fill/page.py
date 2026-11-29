from __future__ import annotations

import copy
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal, Slot
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QVBoxLayout, QWidget
from surveycore.core.reverse_fill.schema import REVERSE_FILL_FORMAT_AUTO, ReverseFillSpec
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_metas

from software.core.config.schema import RuntimeConfig
from software.providers.common import SURVEY_PROVIDER_WJX, normalize_survey_provider
from software.ui.helpers.message_bar import InfoBar
from software.ui.helpers.theme_style import apply_transparent_stacked_widget
from software.ui.pages.workbench.reverse_fill.actions import (
    apply_excel_source_path,
    bind_reverse_fill_events,
    browse_excel_file,
    extract_excel_path_from_drop,
    mime_has_excel_file,
    on_format_changed,
    on_parse_clicked,
    on_reverse_fill_threads_changed,
    on_start_clicked,
    on_start_row_changed,
    on_survey_parse_failed,
    on_survey_parsed,
    on_url_text_changed,
    open_wizard,
)
from software.ui.pages.workbench.reverse_fill.entry_panel import ReverseFillEntryPanel
from software.ui.pages.workbench.reverse_fill.logic import FORMAT_CHOICES
from software.ui.pages.workbench.reverse_fill.preview import (
    PreviewCancellation,
    PreviewDispatcher,
    cancel_preview,
    preview_progress,
    preview_ready,
    refresh_preview,
)
from software.ui.pages.workbench.reverse_fill.workspace_panel import ReverseFillWorkspacePanel
from software.ui.pages.workbench.shared.clipboard import SurveyClipboardMixin
from software.ui.pages.workbench.shared.run_feedback import (
    get_completion_notified,
    get_last_progress,
    get_show_end_toast_after_run,
    init_run_feedback_state,
    set_completion_notified,
    set_last_progress,
    set_show_end_toast_after_run,
    show_feedback_toast,
)
from software.ui.widgets.slide_stacked_widget import HorizontalSlideStackedWidget

if TYPE_CHECKING:
    from software.ui.controller.run_controller import RunController


class ReverseFillPage(SurveyClipboardMixin, QWidget):
    surveyUrlChanged = Signal(str)
    configurationChanged = Signal(dict)
    readinessChanged = Signal(bool, int)
    proceedRequested = Signal(int)

    def __init__(
        self,
        controller: "RunController",
        parent: QWidget | None = None,
        *,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self._embedded = bool(embedded)
        self.controller = controller
        self._questions_info: list[SurveyQuestionMeta] = []
        self._question_entries: list[Any] = []
        self._survey_provider: str = ""
        self._survey_title: str = ""
        self._parsed_url: str = ""
        self._source_path: str = ""
        self._reverse_fill_threads_value: int = 1
        self._selected_format_value: str = REVERSE_FILL_FORMAT_AUTO
        self._start_row_value: int = 1
        self._last_spec: ReverseFillSpec | None = None
        self._last_error: str = ""
        self._open_wizard_handler: Callable[[list[int]], None] | None = None
        self._run_coordinator: Any | None = None
        self._issue_question_nums: list[int] = []
        self._clipboard_parse_ticket = 0
        self._preview_generation = 0
        self._preview_in_flight = False
        self._preview_pending = None
        self._preview_cancel_requested = False
        self._preview_stage = ""
        self._preview_cancellation = PreviewCancellation()
        self._preview_dispatcher = PreviewDispatcher(self)
        self._parse_requested_from_reverse_fill = False
        init_run_feedback_state(self)

        self.setObjectName("reverseFillPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)

        self._build_ui()
        self._bind_events()
        self._preview_dispatcher.finished.connect(self._on_preview_ready)
        self._preview_dispatcher.progress.connect(self._on_preview_progress)
        self.destroyed.connect(self._on_destroyed)

        runtime_snapshot = self.controller.get_runtime_snapshot()
        self.apply_runtime_settings(runtime_snapshot.get("settings") or {})
        random_ip = runtime_snapshot.get("random_ip") or {}
        self.set_random_ip_loading(
            bool(random_ip.get("loading")),
            str(random_ip.get("loading_message") or ""),
        )
        self._refresh_preview()
        self._sync_start_button_state()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.main_stack = HorizontalSlideStackedWidget(self)
        apply_transparent_stacked_widget(self.main_stack)
        root_layout.addWidget(self.main_stack, 1)

        self.entry_panel = ReverseFillEntryPanel(self.main_stack)
        self.workspace_panel = ReverseFillWorkspacePanel(self.main_stack, embedded=self._embedded)

        self.main_stack.addWidget(self.entry_panel)
        self.main_stack.addWidget(self.workspace_panel)
        self.main_stack.setCurrentWidget(
            self.workspace_panel if self._embedded else self.entry_panel
        )

        self.link_card = self.entry_panel.entry_container
        self.url_edit = self.entry_panel.url_edit
        self.qr_btn = self.entry_panel.qr_btn
        self.parse_btn = self.entry_panel.parse_btn
        self._link_entry_widgets = self.entry_panel.entry_widgets()

        self.start_btn = self.workspace_panel.start_btn
        self.open_wizard_btn = self.workspace_panel.open_wizard_btn
        self.cancel_preview_btn = self.workspace_panel.cancel_preview_btn
        self.mapping_table = self.workspace_panel.mapping_table
        self.threads_card = self.workspace_panel.threads_card
        self.format_combo = self.workspace_panel.format_combo
        self.start_row_spin = self.workspace_panel.start_row_spin

        for widget in self._link_entry_widgets:
            widget.installEventFilter(self)

        self._file_drop_widgets = self.workspace_panel.drop_widgets()
        for widget in self._file_drop_widgets:
            try:
                widget.setAcceptDrops(True)
            except Exception:
                pass
            widget.installEventFilter(self)

    def _bind_events(self) -> None:
        bind_reverse_fill_events(self)

    def _on_destroyed(self) -> None:
        self._preview_cancellation.cancel_current()
        self.workspace_panel.stop_animations()

    def hideEvent(self, event) -> None:
        self.workspace_panel.stop_animations()
        super().hideEvent(event)

    def open_workspace_step(self) -> None:
        if self.main_stack.currentWidget() is not self.workspace_panel:
            self.main_stack.setCurrentWidget(self.workspace_panel, isBack=False)

    def return_to_entry_step(self) -> None:
        if self.main_stack.currentWidget() is not self.entry_panel:
            self.main_stack.setCurrentWidget(self.entry_panel, isBack=True)

    def set_open_wizard_handler(self, handler: Callable[[list[int]], None] | None) -> None:
        self._open_wizard_handler = handler

    def set_run_coordinator(self, coordinator: Any) -> None:
        self._run_coordinator = coordinator

    def set_question_context(
        self,
        questions_info: Sequence[SurveyQuestionMeta],
        question_entries: Sequence[Any],
        *,
        survey_title: str = "",
        survey_provider: str = "",
    ) -> None:
        self._questions_info = ensure_survey_question_metas(questions_info or [])
        self._question_entries = list(copy.deepcopy(list(question_entries or [])))
        self._survey_title = str(survey_title or "").strip()
        self._survey_provider = str(survey_provider or "").strip()
        if self._questions_info:
            self._parsed_url = self.url_edit.text().strip()
        self._refresh_preview()
        self._sync_start_button_state()

    def apply_config(self, cfg: RuntimeConfig) -> None:
        with QSignalBlocker(self.url_edit):
            self.url_edit.setText(cfg.url)
        self._source_path = str(cfg.reverse_fill_source_path or "").strip()
        self._start_row_value = max(1, int(cfg.reverse_fill_start_row or 1))
        self._reverse_fill_threads_value = max(1, int(cfg.reverse_fill_threads or 1))
        self.workspace_panel.set_threads_value(self._reverse_fill_threads_value)
        self.workspace_panel.set_start_row_value(self._start_row_value)

        selected_format = str(cfg.reverse_fill_format or REVERSE_FILL_FORMAT_AUTO)
        valid_formats = {value for value, _label in FORMAT_CHOICES}
        self._selected_format_value = (
            selected_format if selected_format in valid_formats else REVERSE_FILL_FORMAT_AUTO
        )
        self.workspace_panel.set_format_value(self._selected_format_value)
        self.apply_runtime_settings({"random_ip_enabled": cfg.random_ip_enabled})
        self._refresh_preview()

    def _selected_format(self) -> str:
        return str(self._selected_format_value or REVERSE_FILL_FORMAT_AUTO)

    def eventFilter(self, watched, event):
        if watched in getattr(self, "_file_drop_widgets", ()):
            if event.type() == QEvent.Type.DragEnter:
                if not self._context_ready():
                    return False
                if isinstance(event, QDragEnterEvent) and self._mime_has_excel_file(event):
                    event.acceptProposedAction()
                    return True
                return False
            if event.type() == QEvent.Type.Drop:
                if not self._context_ready():
                    return False
                if isinstance(event, QDropEvent):
                    file_path = self._extract_excel_path_from_drop(event)
                    if file_path:
                        self._apply_excel_source_path(file_path)
                        event.acceptProposedAction()
                        return True
                return False

        if watched in getattr(self, "_link_entry_widgets", ()):
            if event.type() == QEvent.Type.DragEnter:
                if (
                    isinstance(event, QDragEnterEvent)
                    and self._context_ready()
                    and self._mime_has_excel_file(event)
                ):
                    event.acceptProposedAction()
                    return True
            if event.type() == QEvent.Type.Drop:
                if (
                    isinstance(event, QDropEvent)
                    and self._context_ready()
                    and self._mime_has_excel_file(event)
                ):
                    file_path = self._extract_excel_path_from_drop(event)
                    if file_path:
                        self._apply_excel_source_path(file_path)
                        event.acceptProposedAction()
                        return True

        return super().eventFilter(watched, event)

    def _toast(
        self,
        message: str,
        level: str = "warning",
        duration: int = 2400,
        show_progress: bool = False,
    ) -> InfoBar | None:
        return show_feedback_toast(
            self,
            message,
            level=level,
            duration=duration,
            show_progress=show_progress,
            title="反填页提示",
        )

    def _has_question_entries(self) -> bool:
        try:
            coordinator = getattr(self, "_run_coordinator", None)
            if coordinator is not None:
                return bool(coordinator.has_question_entries())
        except Exception:
            pass
        return False

    def _has_excel_source_path(self) -> bool:
        return bool(str(self._source_path or "").strip())

    def apply_runtime_settings(self, settings: dict) -> None:
        enabled = bool((settings or {}).get("random_ip_enabled", False))
        self.workspace_panel.set_random_ip_checked(enabled)

    def set_random_ip_loading(self, loading: bool, message: str = "") -> None:
        self.workspace_panel.set_random_ip_loading(loading, message)

    def _on_random_ip_toggled(self, enabled: bool) -> None:
        self.controller.request_toggle_random_ip(bool(enabled))
        snapshot = self.controller.get_runtime_snapshot()
        self.apply_runtime_settings(snapshot.get("settings") or {})
        random_ip = snapshot.get("random_ip") or {}
        self.set_random_ip_loading(
            bool(random_ip.get("loading")),
            str(random_ip.get("loading_message") or ""),
        )

    def _sync_start_button_state(self, running: bool | None = None) -> None:
        if running is None:
            running = bool(getattr(self.controller, "running", False))
        spec = self._last_spec
        blocking_count = (
            int(getattr(spec, "blocking_issue_count", 0) or 0) if spec is not None else 0
        )
        target_num = int(getattr(spec, "target_num", 0) or 0) if spec is not None else 0
        enabled = (
            (not bool(running))
            and not self._preview_in_flight
            and spec is not None
            and blocking_count == 0
            and target_num > 0
            and self._has_question_entries()
            and self._has_excel_source_path()
        )
        self.workspace_panel.start_btn.setEnabled(enabled)

        if bool(running):
            self.workspace_panel.footer_hint_label.setText("任务执行中")
        elif self._preview_in_flight:
            self.workspace_panel.footer_hint_label.setText("正在校验 Excel 数据")
        elif not self._has_excel_source_path():
            self.workspace_panel.footer_hint_label.setText("请选择问卷星导出的 Excel 文件")
        elif spec is None:
            self.workspace_panel.footer_hint_label.setText(self._last_error or "等待校验结果")
        elif blocking_count > 0:
            self.workspace_panel.footer_hint_label.setText("存在阻塞项，请先处理异常后再开始执行")
        elif target_num <= 0:
            self.workspace_panel.footer_hint_label.setText("没有可提交的有效样本行")
        else:
            self.workspace_panel.footer_hint_label.setText(f"准备就绪，将提交 {target_num} 份问卷")
        self.readinessChanged.emit(bool(enabled), int(target_num if enabled else 0))

    def is_ready_for_run(self) -> bool:
        spec = self._last_spec
        blocking_count = (
            int(getattr(spec, "blocking_issue_count", 0) or 0) if spec is not None else 0
        )
        target_num = int(getattr(spec, "target_num", 0) or 0) if spec is not None else 0
        return (
            not self._preview_in_flight
            and spec is not None
            and blocking_count == 0
            and target_num > 0
            and self._has_question_entries()
            and self._has_excel_source_path()
        )

    def current_target_num(self) -> int:
        spec = self._last_spec
        if spec is None:
            return 0
        return max(0, int(getattr(spec, "target_num", 0) or 0))

    def reset_run_progress(self, target: int = 0) -> None:
        _ = target
        set_last_progress(self, 0)
        set_completion_notified(self, False)

    def update_status(self, text: str, current: int, target: int) -> None:
        if str(text or "").strip() == "正在初始化":
            set_last_progress(self, 0)
            return
        progress = 0
        if int(target or 0) > 0:
            progress = min(100, int((int(current or 0) / max(int(target or 0), 1)) * 100))
        set_last_progress(self, progress)
        if (
            int(target or 0) > 0
            and int(current or 0) >= int(target or 0)
            and not get_completion_notified(self)
        ):
            set_completion_notified(self, True)

    def on_run_state_changed(self, running: bool) -> None:
        if running:
            set_completion_notified(self, False)
            self.workspace_panel.set_running_state(True, completed=False)
            self._sync_start_button_state(running=True)
            return
        completed = bool(get_completion_notified(self) or get_last_progress(self) >= 100)
        self.workspace_panel.set_running_state(False, completed=completed)
        self._sync_start_button_state(running=False)
        if not get_completion_notified(self):
            set_show_end_toast_after_run(self, True)

    def on_pause_state_changed(self, paused: bool, reason: str = "") -> None:
        if not getattr(self.controller, "running", False):
            return
        if paused:
            msg = f"已暂停：{reason}" if reason else "已暂停"
            self._toast(msg, "warning", 2200)

    def on_run_finished(self) -> None:
        if not get_show_end_toast_after_run(self):
            return
        set_show_end_toast_after_run(self, False)

    def _on_start_clicked(self) -> None:
        if self._embedded:
            from software.ui.pages.workbench.reverse_fill.actions import (
                prepare_reverse_fill_start_target,
                validate_reverse_fill_start_url,
            )

            if not validate_reverse_fill_start_url(self):
                return
            if not prepare_reverse_fill_start_target(self):
                return
            self.proceedRequested.emit(self.current_target_num())
            return
        on_start_clicked(self)

    def _on_resume_clicked(self) -> None:
        coordinator = getattr(self, "_run_coordinator", None)
        if coordinator is None:
            self._toast("主页尚未完成初始化，暂时不能继续执行", "error", duration=3000)
            return
        resume_run = getattr(self.controller, "resume_run", None)
        if callable(resume_run):
            resume_run()

    def _context_ready(self) -> bool:
        provider = normalize_survey_provider(self._survey_provider, default="")
        current_url = self.url_edit.text().strip()
        return (
            provider == SURVEY_PROVIDER_WJX
            and bool(self._questions_info)
            and bool(self._parsed_url)
            and current_url == self._parsed_url
        )

    def _browse_excel_file(self) -> None:
        browse_excel_file(self)

    def _on_reverse_fill_threads_changed(self, value: int) -> None:
        on_reverse_fill_threads_changed(self, value)

    def _on_format_changed(self, fmt: str) -> None:
        on_format_changed(self, fmt)

    def _on_start_row_changed(self, value: int) -> None:
        on_start_row_changed(self, value)

    def _mime_has_excel_file(self, event: QDragEnterEvent | QDropEvent) -> bool:
        return mime_has_excel_file(event)

    def _extract_excel_path_from_drop(self, event: QDropEvent) -> str:
        return extract_excel_path_from_drop(self, event)

    def _apply_excel_source_path(self, file_path: str) -> None:
        apply_excel_source_path(self, file_path)

    def _on_parse_clicked(self) -> None:
        on_parse_clicked(self)

    def _on_url_text_changed(self, text: str) -> None:
        on_url_text_changed(self, text)

    def _on_survey_parsed(self, info: list, title: str) -> None:
        on_survey_parsed(self, info, title)

    def present_parse_succeeded(self, info: list, title: str) -> None:
        self._on_survey_parsed(info, title)

    def _on_survey_parse_failed(self, error_msg: str) -> None:
        on_survey_parse_failed(self, error_msg)

    def present_parse_failed(self, error_msg: str) -> None:
        self._on_survey_parse_failed(error_msg)

    def _open_wizard(self) -> None:
        open_wizard(self)

    def _refresh_preview(self) -> None:
        refresh_preview(self)

    @Slot(int, object, str, bool)
    def _on_preview_ready(
        self,
        ticket: int,
        spec: object,
        error: str,
        cancelled: bool,
    ) -> None:
        preview_ready(self, ticket, cast(ReverseFillSpec | None, spec), error, cancelled)

    @Slot(int, str, int, int)
    def _on_preview_progress(self, ticket: int, stage: str, current: int, total: int) -> None:
        preview_progress(self, ticket, stage, current, total)

    def _cancel_preview(self) -> None:
        cancel_preview(self)
