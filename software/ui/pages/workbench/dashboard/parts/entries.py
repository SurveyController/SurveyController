from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QDialog
from shiboken6 import isValid
from surveycore.core.questions.config import QuestionEntry
from surveycore.models import OptionFillText
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.pages.workbench.question_editor.wizard_dialog import (
    QuestionWizardBase,
    QuestionWizardDialog,
    QuestionWizardPanel,
)

WizardResultGetter = Callable[[QuestionWizardBase], dict[int, Any]]
WizardEntryApplier = Callable[[QuestionEntry, Any], None]
WizardApplyRule = tuple[WizardResultGetter, WizardEntryApplier]


def _normalize_wizard_weights(raw: Any) -> Any:
    if isinstance(raw, list) and any(isinstance(item, (list, tuple)) for item in raw):
        cleaned: list[list[float]] = []
        for row in raw:
            if not isinstance(row, (list, tuple)):
                continue
            cleaned.append([float(max(0, value)) for value in row])
        return cleaned
    if isinstance(raw, list):
        return [float(max(0, value)) for value in raw]
    return raw


def _apply_result_updates(
    entries: list[QuestionEntry],
    updates: dict[int, Any],
    applier: WizardEntryApplier,
) -> None:
    for idx, value in updates.items():
        if 0 <= idx < len(entries):
            applier(entries[idx], value)


def _apply_distribution_result(entry: QuestionEntry, raw_weights: Any) -> None:
    normalized = _normalize_wizard_weights(raw_weights)
    entry.custom_weights = normalized
    entry.probabilities = normalized
    entry.distribution_mode = "custom"


def _apply_text_result(entry: QuestionEntry, texts: list[str]) -> None:
    entry.texts = texts


def _apply_location_result(entry: QuestionEntry, parts: list[str]) -> None:
    entry.location_parts = [str(item or "").strip() for item in list(parts or [])[:3]]


def _apply_option_fill_result(
    entry: QuestionEntry, option_fill_texts: list[OptionFillText]
) -> None:
    if entry.question_type not in ("single", "multiple", "dropdown"):
        return
    entry.option_fill_texts = (
        option_fill_texts if any(text for text in option_fill_texts if text) else None
    )


def _apply_text_random_mode_result(entry: QuestionEntry, random_mode: str) -> None:
    entry.text_random_mode = str(random_mode or "none") if entry.question_type == "text" else "none"


def _apply_text_random_int_range_result(entry: QuestionEntry, int_range: list[int]) -> None:
    entry.text_random_int_range = int_range if entry.question_type == "text" else []


def _apply_ai_flag_result(entry: QuestionEntry, enabled: bool) -> None:
    entry.ai_enabled = bool(enabled) if entry.question_type in ("text", "multi_text") else False


def _apply_attached_select_result(
    entry: QuestionEntry, attached_configs: list[dict[str, Any]]
) -> None:
    entry.attached_option_selects = attached_configs


def _apply_multi_text_blank_modes_result(entry: QuestionEntry, modes: list[str]) -> None:
    entry.multi_text_blank_modes = modes


def _apply_multi_text_blank_int_ranges_result(
    entry: QuestionEntry, int_ranges: list[list[int]]
) -> None:
    entry.multi_text_blank_int_ranges = int_ranges


def _apply_multi_text_blank_ai_flags_result(entry: QuestionEntry, flags: list[bool]) -> None:
    entry.multi_text_blank_ai_flags = flags


def _apply_dimension_result(entry: QuestionEntry, dimension: str | None) -> None:
    entry.dimension = dimension


def _apply_bias_preset_result(entry: QuestionEntry, bias: Any) -> None:
    entry.psycho_bias = bias


_WIZARD_DISTRIBUTION_RULES: Sequence[WizardApplyRule] = (
    (QuestionWizardDialog.get_results, _apply_distribution_result),
)

_WIZARD_TEXT_RULES: Sequence[WizardApplyRule] = (
    (QuestionWizardDialog.get_text_results, _apply_text_result),
    (QuestionWizardDialog.get_location_results, _apply_location_result),
    (QuestionWizardDialog.get_option_fill_results, _apply_option_fill_result),
    (QuestionWizardDialog.get_text_random_modes, _apply_text_random_mode_result),
    (QuestionWizardDialog.get_text_random_int_ranges, _apply_text_random_int_range_result),
    (QuestionWizardDialog.get_ai_flags, _apply_ai_flag_result),
    (QuestionWizardDialog.get_attached_select_results, _apply_attached_select_result),
    (QuestionWizardDialog.get_multi_text_blank_modes, _apply_multi_text_blank_modes_result),
    (
        QuestionWizardDialog.get_multi_text_blank_int_ranges,
        _apply_multi_text_blank_int_ranges_result,
    ),
    (QuestionWizardDialog.get_multi_text_blank_ai_flags, _apply_multi_text_blank_ai_flags_result),
)

_WIZARD_META_RULES: Sequence[WizardApplyRule] = (
    (QuestionWizardDialog.get_dimensions, _apply_dimension_result),
    (QuestionWizardDialog.get_bias_presets, _apply_bias_preset_result),
)


_STEP_ORDER: dict[str, int] = {
    "import": 0,
    "questions": 1,
    "strategy": 2,
    "run_setup": 3,
    "execution": 4,
}


class DashboardEntriesMixin:
    _inline_wizard: QuestionWizardPanel | None = None
    wizard_host: Any = None
    question_step_host: Any = None
    question_search_slot: Any = None
    question_mode_stack: Any = None
    strategy_step_host: Any = None
    main_stack: Any = None
    home_view: Any = None
    run_setup_host: Any = None
    run_setup_panel: Any = None
    execution_host: Any = None
    reverse_fill_page: Any = None
    _survey_title: str = ""
    _current_step: str = "import"
    _fill_mode: str = "standard"
    _scheduled_mode: bool = False
    if TYPE_CHECKING:
        workbench_state: Any
        _toast: Callable[..., Any]
        controller: Any
        stepChanged: Any

        def set_fill_mode(self, mode: str, *, emit: bool = True) -> None: ...

    def _set_current_step(self, step_key: str) -> None:
        self._current_step = step_key
        step_changed = getattr(self, "stepChanged", None)
        if step_changed is not None:
            step_changed.emit(step_key)

    def _step_is_back(self, target_step: str) -> bool:
        return _STEP_ORDER.get(target_step, 0) < _STEP_ORDER.get(self._current_step, 0)

    def _apply_wizard_results(self, entries: list[QuestionEntry], dlg: QuestionWizardBase) -> None:
        for rules in (_WIZARD_DISTRIBUTION_RULES, _WIZARD_TEXT_RULES, _WIZARD_META_RULES):
            for getter, applier in rules:
                _apply_result_updates(entries, getter(dlg), applier)

    def close_inline_question_wizard(self, *, return_home: bool = True) -> None:
        panel = self._inline_wizard
        self._inline_wizard = None
        wizard_host = self.wizard_host
        main_stack = self.main_stack
        home_view = self.home_view
        if wizard_host is not None and wizard_host.layout() is not None and panel is not None:
            wizard_host.layout().removeWidget(panel)
        search_slot = getattr(self, "question_search_slot", None)
        if search_slot is not None and search_slot.layout() is not None and panel is not None:
            search_edit = getattr(panel, "_search_edit", None)
            if search_edit is not None and isValid(search_edit):
                search_slot.layout().removeWidget(search_edit)
                search_edit.setParent(panel)
        if panel is not None:
            try:
                if isValid(panel):
                    panel.hide()
                    panel.deleteLater()
            except Exception:
                pass
        if return_home and main_stack is not None and home_view is not None:
            main_stack.setCurrentWidget(home_view, isBack=True)
            self._set_current_step("import")

    def return_to_home_view(self) -> None:
        self._scheduled_mode = False
        self.close_inline_question_wizard(return_home=False)
        scheduled_panel = getattr(self, "scheduled_prefill_panel", None)
        if scheduled_panel is not None and hasattr(scheduled_panel, "stop_countdown"):
            scheduled_panel.stop_countdown()
        if self.main_stack is not None and self.home_view is not None:
            self.main_stack.setCurrentWidget(self.home_view, isBack=True)
            self._set_current_step("import")

    def open_scheduled_prefill_step(self, *, is_back: bool = False) -> None:
        scheduled_host = getattr(self, "scheduled_prefill_host", None)
        if self.main_stack is None or scheduled_host is None:
            self.return_to_home_view()
            return
        self.close_inline_question_wizard(return_home=False)
        self.main_stack.setCurrentWidget(scheduled_host, isBack=is_back)
        self._set_current_step("questions")

    def open_strategy_step(self, *, is_back: bool = False) -> None:
        if self.main_stack is None or self.strategy_step_host is None:
            self.open_run_setup_step(
                self._survey_title,
                len(self.workbench_state.get_entries()),
            )
            return
        self.main_stack.setCurrentWidget(self.strategy_step_host, isBack=is_back)
        self._set_current_step("strategy")

    def open_run_setup_step(
        self,
        survey_title: str = "",
        question_count: int = 0,
        *,
        is_back: bool = False,
        reverse_fill_target: int | None = None,
        scheduled_mode: bool | None = None,
    ) -> None:
        if self.main_stack is None or self.run_setup_host is None or self.run_setup_panel is None:
            self.return_to_home_view()
            return
        is_scheduled = (
            bool(scheduled_mode)
            if scheduled_mode is not None
            else bool(getattr(self, "_scheduled_mode", False))
        )
        if hasattr(self.run_setup_panel, "set_scheduled_mode"):
            self.run_setup_panel.set_scheduled_mode(is_scheduled)
        is_reverse = (not is_scheduled) and (self._fill_mode == "reverse_fill")
        effective_target = reverse_fill_target
        if is_reverse and effective_target is None and self.reverse_fill_page is not None:
            effective_target = self.reverse_fill_page.current_target_num()
        if hasattr(self.run_setup_panel, "set_reverse_fill_mode"):
            self.run_setup_panel.set_reverse_fill_mode(
                is_reverse,
                int(effective_target or 0),
            )
        self.run_setup_panel.set_survey_summary(survey_title, question_count)
        self.run_setup_panel.render_runtime_snapshot(self.controller.get_runtime_snapshot())
        self.main_stack.setCurrentWidget(self.run_setup_host, isBack=is_back)
        self._set_current_step("run_setup")

    def open_execution_step(self) -> None:
        if self.main_stack is None or self.execution_host is None:
            return
        self.main_stack.setCurrentWidget(self.execution_host, isBack=False)
        self._set_current_step("execution")

    def return_to_run_setup_step(self) -> None:
        if self.main_stack is None or self.run_setup_host is None:
            self.return_to_home_view()
            return
        cfg = self.workbench_state.snapshot()
        if bool(getattr(self, "_scheduled_mode", False)):
            filled_rules = [
                r
                for r in list(getattr(cfg, "scheduled_prefill_rules", []) or [])
                if r.get("keyword") and r.get("answer")
            ]
            self.open_run_setup_step(
                cfg.survey_title or self._survey_title,
                len(filled_rules),
                is_back=True,
                scheduled_mode=True,
            )
            return
        if not list(cfg.question_entries or []) and getattr(self, "scheduled_prefill_host", None):
            self.open_scheduled_prefill_step(is_back=True)
            return
        self.open_run_setup_step(
            cfg.survey_title or self._survey_title,
            len(cfg.question_entries or []),
            is_back=True,
        )

    def _proceed_from_strategy_to_run_setup(self) -> None:
        cfg = self.workbench_state.snapshot()
        self.open_run_setup_step(
            cfg.survey_title or self._survey_title,
            len(cfg.question_entries or []),
            is_back=False,
        )

    def _return_from_run_setup(self) -> None:
        if bool(getattr(self, "_scheduled_mode", False)):
            self.open_scheduled_prefill_step(is_back=True)
            return
        if self._fill_mode == "reverse_fill":
            self.navigate_to_step("questions")
            return
        self.open_strategy_step(is_back=True)

    def _reopen_inline_wizard_from_strategy(self) -> None:
        self._reopen_inline_wizard_from_run_setup()

    def _ensure_inline_wizard_open(self, *, is_back: bool) -> None:
        entries = self.workbench_state.get_entries()
        info = self.workbench_state.entry_questions_info or []
        if not entries:
            self._toast("当前没有可编辑的题目", "warning")
            self.return_to_home_view()
            return
        title = self._survey_title or ""

        def _after_reedit(accepted: bool) -> None:
            if not accepted:
                return
            self.workbench_state.set_questions(info, entries)

        self.open_inline_question_wizard(
            entries,
            info,
            title,
            on_finished=_after_reedit,
            is_back=is_back,
        )

    def _reopen_inline_wizard_from_run_setup(self) -> None:
        self._ensure_inline_wizard_open(is_back=True)

    def navigate_to_step(self, step_key: str) -> None:
        if step_key == self._current_step:
            return
        is_back = self._step_is_back(step_key)
        if step_key == "import":
            self.return_to_home_view()
            return
        if step_key == "questions":
            if bool(getattr(self, "_scheduled_mode", False)):
                self.open_scheduled_prefill_step(is_back=is_back)
                return
            if self._fill_mode == "reverse_fill":
                if self.main_stack is not None and self.question_step_host is not None:
                    self.set_fill_mode("reverse_fill", emit=False)
                    self.main_stack.setCurrentWidget(self.question_step_host, isBack=is_back)
                    self._set_current_step("questions")
                return
            self._ensure_inline_wizard_open(is_back=is_back)
            return
        if step_key == "strategy":
            if bool(getattr(self, "_scheduled_mode", False)) or self._fill_mode == "reverse_fill":
                return
            self.open_strategy_step(is_back=is_back)
            return
        if step_key == "run_setup":
            cfg = self.workbench_state.snapshot()
            if bool(getattr(self, "_scheduled_mode", False)):
                filled_rules = [
                    r
                    for r in list(getattr(cfg, "scheduled_prefill_rules", []) or [])
                    if r.get("keyword") and r.get("answer")
                ]
                self.open_run_setup_step(
                    cfg.survey_title or self._survey_title,
                    len(filled_rules),
                    is_back=is_back,
                    scheduled_mode=True,
                )
                return
            self.open_run_setup_step(
                cfg.survey_title or self._survey_title,
                len(cfg.question_entries or []),
                is_back=is_back,
            )
            return
        if step_key == "execution":
            self.open_execution_step()

    def open_inline_question_wizard(
        self,
        entries: list[QuestionEntry],
        info: list[SurveyQuestionMeta | dict[str, Any]],
        survey_title: str | None = None,
        *,
        on_finished: Callable[[bool], None] | None = None,
        pop_out_on_cancel: bool = True,
        is_back: bool = False,
    ) -> None:
        if not entries:
            self._toast("请先解析问卷或载入配置", "warning")
            if callable(on_finished):
                on_finished(False)
            return
        if self.wizard_host is None or self.main_stack is None or self.wizard_host.layout() is None:
            accepted = self.run_question_wizard(entries, info, survey_title)
            if callable(on_finished):
                on_finished(accepted)
            return

        self.close_inline_question_wizard(return_home=False)
        title = survey_title if survey_title is not None else self._survey_title
        reliability_mode_enabled = (
            self.run_setup_panel.get_reliability_mode_enabled()
            if self.run_setup_panel is not None
            else True
        )
        media_fetcher = getattr(self.controller, "fetch_question_media", None)
        panel = QuestionWizardPanel(
            entries,
            info,
            title,
            parent=self.wizard_host,
            reliability_mode_enabled=reliability_mode_enabled,
            media_fetcher=media_fetcher,
        )
        self._inline_wizard = panel
        self.wizard_host.layout().addWidget(panel)
        search_slot = getattr(self, "question_search_slot", None)
        search_edit = getattr(panel, "_search_edit", None)
        if search_slot is not None and search_slot.layout() is not None and search_edit is not None:
            search_edit.setParent(search_slot)
            search_slot.layout().addWidget(search_edit)
            search_slot.show()
        target_host = self.question_step_host or self.wizard_host
        if hasattr(self, "question_mode_stack") and self.question_mode_stack is not None:
            self.question_mode_stack.setCurrentWidget(self.wizard_host)
        self.main_stack.setCurrentWidget(target_host, isBack=is_back)
        self._set_current_step("questions")

        def _finish(accepted: bool) -> None:
            if self._inline_wizard is not panel:
                return
            applied = False
            try:
                if accepted:
                    self._apply_wizard_results(entries, panel)
                    applied = True
            except ValueError as exc:
                self._toast(f"配置应用失败：{exc}", "error")
                applied = False
            finally:
                self.close_inline_question_wizard(return_home=not applied and pop_out_on_cancel)
            if callable(on_finished):
                on_finished(applied)
            if applied:
                self.open_strategy_step(is_back=False)

        panel.accepted.connect(lambda: _finish(True))
        panel.rejected.connect(lambda: _finish(False))

    def run_question_wizard(
        self,
        entries: list[QuestionEntry],
        info: list[SurveyQuestionMeta | dict[str, Any]],
        survey_title: str | None = None,
    ) -> bool:
        if not entries:
            self._toast("请先解析问卷或载入配置", "warning")
            return False
        title = survey_title if survey_title is not None else self._survey_title
        reliability_mode_enabled = (
            self.run_setup_panel.get_reliability_mode_enabled()
            if self.run_setup_panel is not None
            else True
        )
        media_fetcher = getattr(self.controller, "fetch_question_media", None)
        dlg = QuestionWizardDialog(
            entries,
            info,
            title,
            parent=self,
            reliability_mode_enabled=reliability_mode_enabled,
            media_fetcher=media_fetcher,
        )
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        try:
            if accepted:
                self._apply_wizard_results(entries, dlg)
                return True
            return False
        except ValueError as exc:
            self._toast(f"配置应用失败：{exc}", "error")
            return False
        finally:
            try:
                if isValid(dlg):
                    dlg.deleteLater()
            except Exception:
                pass
