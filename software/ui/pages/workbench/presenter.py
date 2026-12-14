from __future__ import annotations

import copy
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Slot
from surveycore.providers.contracts import (
    SurveyDefinition,
    SurveyQuestionMeta,
    ensure_survey_question_metas,
)

from software.core.config.codec import build_runtime_config_snapshot
from software.core.config.schema import RuntimeConfig
from software.core.scheduled_prefill import apply_prefill_rules_to_survey
from software.logging.action_logger import log_action
from software.ui.controller.presentation import RuntimeViewDict
from software.ui.pages.workbench.dashboard.page import DashboardPage
from software.ui.pages.workbench.reverse_fill.page import ReverseFillPage
from software.ui.pages.workbench.session import WorkbenchRunCoordinator, WorkbenchState
from software.ui.pages.workbench.strategy.page import QuestionStrategyPage

_QUESTION_SYNC_FIELDS = frozenset(
    {"survey_title", "survey_provider", "question_entries", "questions_info"}
)


class WorkbenchPresenter:
    def __init__(self, *, controller: Any, host: Any) -> None:
        self.controller = controller
        self.host = host
        self._last_running_state: bool | None = None
        self._last_pause_state: tuple[bool, str] | None = None
        self.state = WorkbenchState(host)
        self.strategy_page = QuestionStrategyPage(host)
        self.dashboard = DashboardPage(controller, self.state, self.strategy_page, host)
        self.run_coordinator = WorkbenchRunCoordinator(
            controller=controller, state=self.state, dashboard=self.dashboard
        )
        self.dashboard.set_run_coordinator(self.run_coordinator)
        self.reverse_fill_page = ReverseFillPage(controller, host)
        self.run_coordinator.bind_reverse_fill_page(self.reverse_fill_page)
        self.reverse_fill_page.set_run_coordinator(self.run_coordinator)
        self.dashboard.attach_reverse_fill_page(self.reverse_fill_page)

        self.dashboard.setObjectName("dashboard")
        self.strategy_page.setObjectName("strategy")
        self.reverse_fill_page.setObjectName("reverse_fill")
        self.reverse_fill_page.set_open_wizard_handler(self.open_reverse_fill_wizard)

        self._bind_workbench_signals()
        self.sync_wizard_navigation()

    def _bind_workbench_signals(self) -> None:
        self.reverse_fill_page.surveyUrlChanged.connect(self.state.set_url)
        self.dashboard.url_edit.textChanged.connect(self.state.set_url)
        self.state.configChanged.connect(self._render_draft_config)
        self.strategy_page.strategyChanged.connect(self._store_strategy_config)
        self.reverse_fill_page.configurationChanged.connect(
            lambda changes: self.state.update_settings(**changes)
        )
        self.reverse_fill_page.readinessChanged.connect(
            lambda _r, _t: self.sync_wizard_navigation()
        )
        self.dashboard.stepChanged.connect(lambda _s: self.sync_wizard_navigation())
        self.dashboard.fillModeChanged.connect(self._on_fill_mode_changed)
        self.controller.surveySnapshotChanged.connect(
            self.on_survey_snapshot_changed, Qt.ConnectionType.QueuedConnection
        )
        self.controller.runtimeSnapshotChanged.connect(
            self.on_runtime_snapshot_changed, Qt.ConnectionType.QueuedConnection
        )

    def _on_fill_mode_changed(self, mode: str) -> None:
        if mode == "standard":
            self.state.update_settings(reverse_fill_enabled=False, reverse_fill_source_path="")
            self.reverse_fill_page.apply_config(self.state.snapshot())
        self.sync_wizard_navigation()

    def apply_config(self, cfg: RuntimeConfig) -> None:
        self.state.apply_config(cfg)

    def _render_draft_config(self, cfg: RuntimeConfig, changed_fields: frozenset[str]) -> None:
        if changed_fields == frozenset(cfg.__dataclass_fields__):
            self.dashboard.apply_config(cfg)
            self.reverse_fill_page.apply_config(cfg)
            self.strategy_page.set_questions_info(cfg.questions_info or [])
            self.strategy_page.set_entries(self.state.entries, self.state.entry_questions_info)
            self.strategy_page.set_rules(cfg.answer_rules or [])
            self.strategy_page.set_dimension_groups(cfg.dimension_groups or [])
            self.dashboard.update_question_meta(
                cfg.survey_title or "", len(cfg.question_entries or [])
            )
            self.sync_reverse_fill_context()
            self.sync_wizard_navigation()
            return

        if "url" in changed_fields:
            self._render_survey_url(cfg.url)
        if changed_fields & _QUESTION_SYNC_FIELDS:
            self.dashboard.update_question_meta(cfg.survey_title, len(cfg.question_entries or []))
            self.strategy_page.set_questions_info(cfg.questions_info or [])
            self.strategy_page.set_entries(self.state.entries, self.state.entry_questions_info)
            self.sync_reverse_fill_context()
            self.sync_wizard_navigation()
        elif "allow_weixin" in changed_fields:
            self.sync_wizard_navigation()
        if "answer_rules" in changed_fields:
            self.strategy_page.set_rules(cfg.answer_rules or [])
        if "dimension_groups" in changed_fields:
            self.strategy_page.set_dimension_groups(cfg.dimension_groups or [])

    def _store_strategy_config(self) -> None:
        self.state.update_settings(
            question_entries=self.strategy_page.get_entries(),
            answer_rules=self.strategy_page.get_rules(),
            dimension_groups=self.strategy_page.get_dimension_groups(),
        )

    def _render_survey_url(self, url: str) -> None:
        text = str(url or "").strip()
        for editor in (self.dashboard.url_edit, self.reverse_fill_page.url_edit):
            if str(editor.text() or "").strip() != text:
                with QSignalBlocker(editor):
                    editor.setText(text)
        self.reverse_fill_page._refresh_preview()

    def load_saved_config(self, *, strict: bool = False) -> RuntimeConfig:
        cfg = self.controller.load_saved_config(strict=strict)
        self.apply_config(cfg)
        self.controller.refresh_random_ip_counter()
        return cfg

    def load_config_from_path(self, path: str) -> RuntimeConfig:
        cfg = self.controller.load_saved_config(path, strict=True)
        self.apply_config(cfg)
        self.controller.refresh_random_ip_counter()
        return cfg

    def build_current_config_snapshot(self) -> RuntimeConfig:
        return build_runtime_config_snapshot(self.state.snapshot())

    @Slot(dict)
    def on_survey_snapshot_changed(self, snapshot: dict[str, Any]) -> None:
        snap = snapshot or {}
        phase = str(snap.get("phase") or "")
        parsed_url = str(snap.get("url") or "")
        self.state.set_url(parsed_url)
        if phase == "scheduled":
            self._clear_parsed_questions_state()
            parsed_title = str(snap.get("survey_title") or "")
            self.state.update_settings(
                url=parsed_url,
                survey_title=parsed_title,
                survey_provider=str(snap.get("survey_provider") or "wjx"),
                allow_weixin=True,
            )
            self.dashboard.present_parse_scheduled(
                url=parsed_url,
                title=parsed_title,
                opens_at_iso=str(snap.get("scheduled_opens_at") or ""),
                server_offset_seconds=float(snap.get("scheduled_server_offset_seconds") or 0.0),
            )
            self.sync_wizard_navigation()
            return
        if phase == "error":
            self.on_survey_parse_failed(
                str(snap.get("parse_error") or ""),
                unavailable=snap.get("error_code") == "survey_unavailable",
            )
            return
        if phase in {"idle", "parsing"}:
            self._clear_parsed_questions_state()
            return
        if phase != "ready":
            return

        questions = ensure_survey_question_metas(snap.get("questions_info") or [])
        parsed_title = str(snap.get("survey_title") or "") or "问卷"
        entries = list(snap.get("question_entries") or [])
        if getattr(self.dashboard, "_apply_scheduled_prefill_on_parse", False):
            self.dashboard._apply_scheduled_prefill_on_parse = False
            prefill_rules = list(
                getattr(self.state.snapshot(), "scheduled_prefill_rules", []) or []
            )
            if prefill_rules and questions:
                definition = SurveyDefinition(
                    provider=str(snap.get("survey_provider") or "wjx"),
                    title=parsed_title,
                    questions=list(questions),
                    allow_weixin=snap.get("allow_weixin"),
                )
                questions, entries, _ = apply_prefill_rules_to_survey(
                    definition, prefill_rules, survey_url=parsed_url
                )
        self.state.update_settings(
            url=parsed_url,
            survey_title=parsed_title,
            survey_provider=str(snap.get("survey_provider") or "wjx"),
            allow_weixin=snap.get("allow_weixin"),
        )
        self.dashboard.present_parse_succeeded(questions, parsed_title)
        self.reverse_fill_page.present_parse_succeeded(questions, parsed_title)
        if getattr(self.dashboard, "_open_wizard_after_parse", False):
            self.dashboard._open_wizard_after_parse = False
            info_snapshot = copy.deepcopy(questions)
            QTimer.singleShot(
                0,
                lambda: self.open_parse_wizard_after_parse(
                    info_snapshot, parsed_title, entries=entries
                ),
            )
            return
        self.state.set_questions(questions, entries)
        self.dashboard.update_question_meta(parsed_title, len(entries))
        self.sync_reverse_fill_context()

    def on_survey_parse_failed(self, msg: str, *, unavailable: bool = False) -> None:
        text = str(msg or "").strip()
        self._clear_parsed_questions_state()
        self.dashboard.present_parse_failed(text, unavailable=unavailable)
        self.reverse_fill_page.present_parse_failed(text)
        self.dashboard._open_wizard_after_parse = False

    def _clear_parsed_questions_state(self) -> None:
        self.state.update_settings(
            question_entries=[],
            questions_info=[],
            survey_title="",
            allow_weixin=None,
            dimension_groups=[],
        )

    @Slot(dict)
    def on_runtime_snapshot_changed(self, snapshot: RuntimeViewDict) -> None:
        snap = snapshot
        if "random_ip_enabled" in (runtime_settings := snap.get("settings") or {}):
            self.state.update_settings(
                random_ip_enabled=bool(runtime_settings["random_ip_enabled"])
            )
        running = bool(snap.get("running"))
        paused = bool(snap.get("paused"))
        status_text = str(snap.get("status_text") or "")
        progress = snap.get("progress") or {}
        if self._last_running_state != running:
            was_running, self._last_running_state = self._last_running_state, running
            self.reverse_fill_page.on_run_state_changed(running)
            self.dashboard.on_run_state_changed(running)
            if was_running is not True and running:
                self.dashboard.open_execution_step()
                self.host.switchTo(self.dashboard)
            if was_running and not running and self.dashboard._pending_restart:
                self.dashboard._pending_restart = False
                QTimer.singleShot(0, self.run_coordinator.start)
            self.sync_wizard_navigation()
        self.reverse_fill_page.update_status(
            status_text, int(progress.get("current") or 0), int(progress.get("target") or 0)
        )
        self.dashboard.apply_runtime_snapshot(snap)
        pause_state = (paused, status_text if paused else "")
        if self._last_pause_state != pause_state:
            self._last_pause_state = pause_state
            self.reverse_fill_page.on_pause_state_changed(*pause_state)
            self.dashboard.on_pause_state_changed(*pause_state)

    def sync_reverse_fill_context(self) -> None:
        self.reverse_fill_page.set_question_context(
            self.state.questions_info,
            self.state.get_entries(),
            survey_title=self.state.survey_title,
            survey_provider=self.state.survey_provider,
        )

    def sync_wizard_navigation(self) -> None:
        step_bar = getattr(self.host, "step_bar", None)
        if step_bar is None:
            return
        unlocked = ["import"]
        if self.state.has_question_entries():
            unlocked.append("questions")
            if self.dashboard.current_fill_mode() == "reverse_fill":
                if self.reverse_fill_page.is_ready_for_run():
                    unlocked.append("run_setup")
            else:
                unlocked.extend(("strategy", "run_setup"))
            if bool(self._last_running_state) or bool(
                getattr(self.dashboard, "_has_executed_once", False)
            ):
                unlocked.append("execution")
        step_bar.set_current_step(self.dashboard.current_step())
        step_bar.set_unlocked_steps(unlocked)
        step_bar.set_navigation_locked(bool(self._last_running_state))
        step_bar.set_context_text(self.state.survey_title, weixin_only=self.state.weixin_only)

    def open_reverse_fill_wizard(self, issue_question_nums: list[int]) -> None:
        info = list(self.state.questions_info or [])
        if not info:
            self.host._toast("当前还没有解析出题目，无法打开配置向导。", "warning")
            return
        issue_nums = sorted({int(num) for num in list(issue_question_nums or []) if int(num) > 0})
        if not issue_nums:
            self.host._toast("当前没有需要处理的异常题目。", "warning")
            return
        self.open_parse_wizard_after_parse(
            info, str(self.state.survey_title or "问卷"), issue_question_nums=issue_nums
        )

    def open_parse_wizard_after_parse(
        self,
        info: Sequence[SurveyQuestionMeta | Mapping[str, Any]],
        parsed_title: str,
        *,
        issue_question_nums: list[int] | None = None,
        entries: Sequence[Any] | None = None,
    ) -> None:
        normalized_info = ensure_survey_question_metas(info or [])
        selected_issue_nums = {int(num) for num in list(issue_question_nums or []) if int(num) > 0}

        def _finalize(accepted: bool) -> None:
            nonlocal pending_entries
            if accepted:
                if selected_issue_nums:
                    updated_by_num = {
                        q: e
                        for e in selected_entries
                        if (q := int(getattr(e, "question_num", 0) or 0)) > 0
                    }
                    pending_entries = [
                        copy.deepcopy(
                            updated_by_num.get(int(getattr(e, "question_num", 0) or 0), e)
                        )
                        for e in pending_entries
                    ]
                self.state.set_questions(normalized_info, pending_entries)
                log_action(
                    "UI",
                    "open_parse_wizard",
                    "question_wizard",
                    "main_window",
                    result="accepted",
                    payload={"question_count": len(normalized_info)},
                )
                if not selected_issue_nums:
                    self.dashboard._toast(
                        f"已完成问卷配置（共 {len(pending_entries)} 题）", "success"
                    )
                return

            self.dashboard.update_question_meta(parsed_title, len(self.state.get_entries()))
            log_action(
                "UI",
                "open_parse_wizard",
                "question_wizard",
                "main_window",
                result="cancelled",
                payload={"question_count": len(normalized_info)},
            )
            self.host._toast("已取消自动配置，保留原有题目设置", "warning")

        try:
            pending_entries = (
                self.state.get_entries() if entries is None else copy.deepcopy(list(entries))
            )
            selected_info: list[SurveyQuestionMeta | dict[str, Any]] = list(
                copy.deepcopy(normalized_info)
            )
            selected_entries = pending_entries
            if selected_issue_nums:
                info_by_num = {int(getattr(item, "num", 0) or 0): item for item in selected_info}
                entry_by_num = {
                    q: e
                    for e in selected_entries
                    if (q := int(getattr(e, "question_num", 0) or 0)) > 0
                }
                selected_info = [
                    copy.deepcopy(info_by_num[n]) for n in selected_issue_nums if n in info_by_num
                ]
                selected_entries = [
                    copy.deepcopy(entry_by_num[n]) for n in selected_issue_nums if n in entry_by_num
                ]
                if not selected_info or not selected_entries:
                    self.host._toast("异常题目配置数据不完整，暂时无法打开配置向导。", "warning")
                    return
            if not selected_issue_nums:
                self.dashboard.open_inline_question_wizard(
                    selected_entries, selected_info, parsed_title, on_finished=_finalize
                )
                return
            accepted = self.dashboard.run_question_wizard(
                selected_entries, selected_info, parsed_title
            )
        except Exception as exc:
            logging.exception("自动配置向导打开失败")
            log_action(
                "UI",
                "open_parse_wizard",
                "question_wizard",
                "main_window",
                result="failed",
                level=logging.ERROR,
                detail=exc,
                payload={"question_count": len(normalized_info)},
            )
            self.dashboard.update_question_meta(parsed_title, len(self.state.get_entries()))
            self.dashboard._toast(
                "自动配置向导打开失败，已保留原有题目设置；详细原因已写入日志",
                "error",
                duration=4200,
            )
            return
        _finalize(accepted)
