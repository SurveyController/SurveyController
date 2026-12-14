import contextlib
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeyEvent, QShowEvent
from PySide6.QtWidgets import QBoxLayout, QStackedWidget, QWidget
from qfluentwidgets import Action, CommandBar, PrimaryPushButton, PushButton, SegmentedWidget

from software.core.config.schema import RuntimeConfig
from software.core.scheduled_ai_review import resolve_scheduled_ai_config
from software.integrations.ai.settings import get_ai_readiness_error
from software.providers.common import (
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
    normalize_survey_provider,
)
from software.ui.controller.run_controller import RunController
from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.dashboard.event_binding import bind_dashboard_events
from software.ui.pages.workbench.dashboard.feedback import dashboard_toast
from software.ui.pages.workbench.dashboard.parts.config_io import DashboardConfigIOMixin
from software.ui.pages.workbench.dashboard.parts.entries import DashboardEntriesMixin
from software.ui.pages.workbench.dashboard.parts.run_actions import DashboardRunActionsMixin
from software.ui.pages.workbench.dashboard.parts.survey_parse import DashboardSurveyParseMixin
from software.ui.pages.workbench.dashboard.shortcuts import WizardShortcuts
from software.ui.pages.workbench.dashboard.ui_builder import build_dashboard_page_ui
from software.ui.pages.workbench.session import WorkbenchState
from software.ui.pages.workbench.shared.clipboard import SurveyClipboardMixin
from software.ui.pages.workbench.shared.run_feedback import (
    RunFeedbackState,
    init_run_feedback_state,
)
from software.ui.pages.workbench.strategy.page import QuestionStrategyPage
from software.ui.widgets.config_drawer import ConfigDrawer

if TYPE_CHECKING:
    from software.ui.controller.presentation import RuntimeViewDict

    from ..reverse_fill.page import ReverseFillPage
    from .execution_panel import DashboardExecutionPanel
    from .execution_session_grid import ThreadProgress
    from .run_setup_panel import DashboardRunSetupPanel
    from .scheduled_prefill_panel import ScheduledContext, ScheduledPrefillPanel


class DashboardPage(
    SurveyClipboardMixin,
    DashboardSurveyParseMixin,
    DashboardConfigIOMixin,
    DashboardRunActionsMixin,
    DashboardEntriesMixin,
    QWidget,
):
    _run_feedback: RunFeedbackState | None
    _progress_infobar: InfoBar | None
    _completion_notified: bool
    _last_progress: int
    stepChanged = Signal(str)
    fillModeChanged = Signal(str)

    parse_btn: PrimaryPushButton
    qr_btn: PushButton
    strategy_back_btn: PushButton
    strategy_next_btn: PushButton
    run_setup_panel: DashboardRunSetupPanel
    execution_panel: DashboardExecutionPanel
    scheduled_prefill_host: QWidget
    scheduled_prefill_panel: ScheduledPrefillPanel
    reverse_fill_page: ReverseFillPage | None = None
    question_step_host: QWidget
    strategy_step_host: QWidget
    mode_segmented: SegmentedWidget
    question_search_slot: QWidget
    question_mode_stack: QStackedWidget
    reverse_fill_host: QWidget
    config_command_bar: CommandBar
    config_list_action: Action
    load_cfg_action: Action
    save_cfg_action: Action

    def __init__(
        self,
        controller: RunController,
        workbench_state: WorkbenchState,
        strategy_page: QuestionStrategyPage,
        parent=None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.controller = controller
        self.workbench_state = workbench_state
        self.strategy_page = strategy_page
        self.reverse_fill_page = None
        self.run_coordinator = None
        self._open_wizard_after_parse = False
        self._apply_scheduled_prefill_on_parse = False
        init_run_feedback_state(self)
        self._survey_title = ""
        self._pending_restart = False
        self._is_closing = False
        self._clipboard_parse_ticket = 0
        self._inline_wizard = None
        self._current_step = "import"
        self._fill_mode = "standard"
        self._scheduled_mode = False
        self._has_executed_once = False
        build_dashboard_page_ui(self)
        self.config_drawer = ConfigDrawer(self, self._load_config_from_path)
        bind_dashboard_events(self)
        self.shortcuts = WizardShortcuts(self)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.shortcuts.focus_step()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.shortcuts.handle(event):
            event.accept()
        else:
            super().keyPressEvent(event)

    def attach_reverse_fill_page(self, page: ReverseFillPage | None) -> None:
        self.reverse_fill_page = page
        if page is None:
            return
        if isinstance(host_layout := self.reverse_fill_host.layout(), QBoxLayout):
            page.setParent(self.reverse_fill_host)
            if host_layout.indexOf(page) < 0:
                host_layout.addWidget(page, 1)
        if hasattr(page, "proceedRequested"):
            page.proceedRequested.connect(self._on_reverse_fill_proceed)

    def _on_reverse_fill_proceed(self, target_num: int) -> None:
        self._fill_mode = "reverse_fill"
        self.fillModeChanged.emit("reverse_fill")
        cfg = self.workbench_state.snapshot()
        self.open_run_setup_step(
            cfg.survey_title or self._survey_title,
            len(cfg.question_entries or []),
            reverse_fill_target=target_num,
        )

    def current_fill_mode(self) -> str:
        return self._fill_mode

    def current_step(self) -> str:
        return self._current_step

    def set_fill_mode(self, mode: str, *, emit: bool = True) -> None:
        target = "reverse_fill" if mode == "reverse_fill" else "standard"
        if target == "reverse_fill":
            provider = normalize_survey_provider(
                self.workbench_state.snapshot().survey_provider, default=""
            )
            if provider != SURVEY_PROVIDER_WJX:
                message = {
                    SURVEY_PROVIDER_QQ: "腾讯问卷暂不支持 Excel 反填",
                    SURVEY_PROVIDER_CREDAMO: "Credamo 见数暂不支持 Excel 反填",
                }.get(provider, "Excel 反填仅支持问卷星问卷")
                self._toast(message, "warning")
                target = "standard"

        self._fill_mode = target
        with QSignalBlocker(self.mode_segmented):
            self.mode_segmented.setCurrentItem(target)

        if target == "reverse_fill":
            self.question_mode_stack.setCurrentWidget(self.reverse_fill_host)
            self.question_search_slot.hide()
            if self.reverse_fill_page is not None:
                self.reverse_fill_page.open_workspace_step()
        else:
            self.question_mode_stack.setCurrentWidget(self.wizard_host)
            self.question_search_slot.show()
            if self._inline_wizard is None and self.workbench_state.has_question_entries():
                self._ensure_inline_wizard_open(is_back=False)

        if emit:
            self.fillModeChanged.emit(target)

    def _on_fill_mode_selected(self, route_key: str) -> None:
        self.set_fill_mode(route_key, emit=True)

    def set_run_coordinator(self, coordinator) -> None:
        self.run_coordinator = coordinator

    def present_parse_succeeded(self, info: list, title: str) -> None:
        self._scheduled_mode = False
        self._on_survey_parsed(info, title)

    def present_parse_failed(self, message: str, *, unavailable: bool = False) -> None:
        self._on_survey_parse_failed(message, unavailable=unavailable)

    def present_parse_scheduled(
        self,
        *,
        url: str,
        title: str,
        opens_at_iso: str,
        server_offset_seconds: float,
    ) -> None:
        if self._progress_infobar:
            with contextlib.suppress(RuntimeError):
                self._progress_infobar.close()
            self._progress_infobar = None
        self._open_wizard_after_parse = False
        self._apply_scheduled_prefill_on_parse = False
        self._scheduled_mode = True
        cfg = self.workbench_state.snapshot()
        self.scheduled_prefill_panel.set_scheduled_context(
            url=url,
            title=title,
            opens_at_iso=opens_at_iso,
            server_offset_seconds=server_offset_seconds,
            rules=list(getattr(cfg, "scheduled_prefill_rules", []) or []),
        )
        self.open_scheduled_prefill_step()
        self._toast("问卷尚未开放，已进入定时预填模式", "info", duration=2600)

    def _on_scheduled_rules_changed(self, rules: list[dict[str, str]]) -> None:
        self.workbench_state.update_settings(scheduled_prefill_rules=list(rules or []))

    def _on_scheduled_auto_open_reached(self) -> None:
        context = self.scheduled_prefill_panel.get_scheduled_context()
        url = str(context.get("url") or self.url_edit.text() or "").strip()
        if not url:
            return
        self.workbench_state.update_settings(
            scheduled_prefill_rules=list(context.get("rules") or [])
        )
        self._scheduled_mode = False
        self._apply_scheduled_prefill_on_parse = True
        self._open_wizard_after_parse = True
        self.controller.parse_survey(url)

    def _validate_scheduled_context(
        self, *, return_on_empty_rules: bool = False
    ) -> tuple[ScheduledContext, str, list[dict[str, str]]] | None:
        context = self.scheduled_prefill_panel.get_scheduled_context()
        url = str(context.get("url") or self.url_edit.text() or "").strip()
        if not url:
            self._toast("请先输入问卷链接", "warning")
            return None
        rules = list(context.get("rules") or [])
        filled = [r for r in rules if r.get("keyword") and r.get("answer")]
        if not filled:
            self._toast("请至少填写一条「题目关键词」和「预填答案」", "warning", duration=2600)
            if return_on_empty_rules:
                self.open_scheduled_prefill_step(is_back=True)
            return None
        self.workbench_state.update_settings(scheduled_prefill_rules=rules)
        return context, url, filled

    def _on_scheduled_start_clicked(self) -> None:
        validated = self._validate_scheduled_context()
        if validated is None:
            return
        context, _url, filled_rules = validated
        self._scheduled_mode = True
        self.open_run_setup_step(
            str(context.get("title") or self._survey_title or ""),
            len(filled_rules),
            is_back=False,
            scheduled_mode=True,
        )

    def _start_scheduled_submit_from_run_setup(self) -> None:
        validated = self._validate_scheduled_context(return_on_empty_rules=True)
        if validated is None:
            return
        context, url, filled_rules = validated
        base_config = self.workbench_state.snapshot()
        if getattr(base_config, "scheduled_ai_review_enabled", False):
            review_card = getattr(self.run_setup_panel, "scheduled_ai_review_card", None)
            if review_card is not None and hasattr(review_card, "update_config"):
                review_card.update_config(base_config)
                self.workbench_state.update_settings(
                    scheduled_ai_review_enabled=base_config.scheduled_ai_review_enabled,
                    scheduled_wait_manual_completion=base_config.scheduled_wait_manual_completion,
                    ai_mode=base_config.ai_mode,
                    ai_config_mode=base_config.ai_config_mode,
                    ai_provider=base_config.ai_provider,
                    ai_api_key=base_config.ai_api_key,
                    ai_base_url=base_config.ai_base_url,
                    ai_api_protocol=base_config.ai_api_protocol,
                    ai_model=base_config.ai_model,
                    scheduled_ai_review_system_prompt=base_config.scheduled_ai_review_system_prompt,
                )
            if err := get_ai_readiness_error(resolve_scheduled_ai_config(base_config)):
                self._toast(f"AI 复核配置不完整：{err}", "warning", duration=3000)
                return
        started = self.controller.start_scheduled_submit(
            url=url,
            opens_at=context.get("opens_at") or "",
            server_offset_seconds=float(context.get("server_offset_seconds") or 0.0),
            rules=filled_rules,
            base_config=base_config,
        )
        if not started:
            self._toast("定时预约任务已在运行中，请先停止当前任务", "warning")
            return
        self.scheduled_prefill_panel.stop_countdown()
        self.execution_panel.reset_for_new_run(1)
        self.open_execution_step()
        self._toast("已开启定时等待", "success", 2000)

    def apply_runtime_snapshot(self, snapshot: RuntimeViewDict) -> None:
        self.run_setup_panel.render_runtime_snapshot(snapshot)
        self.execution_panel.apply_runtime_snapshot(snapshot)

    def apply_config(self, cfg: RuntimeConfig) -> None:
        with QSignalBlocker(self.url_edit):
            self.url_edit.setText(cfg.url)
        self.update_question_meta(cfg.survey_title or "", len(cfg.question_entries or []))
        self.run_setup_panel.apply_config(cfg)
        if getattr(self, "scheduled_prefill_panel", None) is not None:
            self.scheduled_prefill_panel.set_rules(
                list(getattr(cfg, "scheduled_prefill_rules", []) or []), emit_signal=False
            )
        is_reverse = bool(getattr(cfg, "reverse_fill_enabled", False)) and bool(
            str(getattr(cfg, "reverse_fill_source_path", "") or "").strip()
        )
        self._fill_mode = "reverse_fill" if is_reverse else "standard"
        with QSignalBlocker(self.mode_segmented):
            self.mode_segmented.setCurrentItem(self._fill_mode)

    def on_run_state_changed(self, running: bool) -> None:
        if running:
            self._has_executed_once = True
        self.execution_panel.on_run_state_changed(running)

    def update_status(self, text: str, current: int, target: int) -> None:
        self.execution_panel.update_status(text, current, target)

    def update_thread_progress(self, payload: ThreadProgress) -> None:
        self.execution_panel.update_thread_progress(payload)

    def on_pause_state_changed(self, paused: bool, reason: str = "") -> None:
        self.execution_panel.on_pause_state_changed(paused, reason)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.config_drawer.sync_to_parent()

    def _toast(
        self,
        text: str,
        level: str = "info",
        duration: int = 2000,
        show_progress: bool = False,
    ):
        return dashboard_toast(
            self, text, level=level, duration=duration, show_progress=show_progress
        )
