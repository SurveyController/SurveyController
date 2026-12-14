from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import TYPE_CHECKING, Protocol, cast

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

if TYPE_CHECKING:
    from PySide6.QtWidgets import QStackedWidget, QWidget

    from software.ui.controller.run_controller import RunController
    from software.ui.helpers.message_bar import InfoBar
    from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
    from software.ui.pages.workbench.question_editor.editor_types import Weights
    from software.ui.pages.workbench.question_editor.question_media_preview import MediaFetcher
    from software.ui.pages.workbench.reverse_fill.page import ReverseFillPage
    from software.ui.pages.workbench.session import WorkbenchState
    from software.ui.widgets.slide_stacked_widget import HorizontalSlideStackedWidget


def _normalize_wizard_weights(raw: Weights) -> list[float] | list[list[float]]:
    if any(isinstance(item, list) for item in raw):
        return [[float(max(0, v)) for v in row] for row in raw if isinstance(row, list)]
    return [float(max(0, v)) for v in raw if not isinstance(v, list)]


def _apply_distribution(entry: QuestionEntry, raw_weights: Weights) -> None:
    normalized = _normalize_wizard_weights(raw_weights)
    entry.custom_weights = normalized
    entry.probabilities = normalized
    entry.distribution_mode = "custom"


def _apply_option_fill(entry: QuestionEntry, texts: list[OptionFillText]) -> None:
    if entry.question_type in ("single", "multiple", "dropdown"):
        entry.option_fill_texts = texts if any(t for t in texts if t) else None


_STEP_ORDER: dict[str, int] = {
    "import": 0,
    "questions": 1,
    "strategy": 2,
    "run_setup": 3,
    "execution": 4,
}


class _MatrixBias(Protocol):
    psycho_bias: list[str]


class DashboardEntriesMixin:
    _inline_wizard: QuestionWizardPanel | None = None
    wizard_host: QWidget
    question_step_host: QWidget
    question_search_slot: QWidget
    question_mode_stack: QStackedWidget
    strategy_step_host: QWidget
    main_stack: HorizontalSlideStackedWidget
    home_view: QWidget
    run_setup_host: QWidget
    run_setup_panel: DashboardRunSetupPanel
    execution_host: QWidget
    reverse_fill_page: ReverseFillPage | None = None
    _survey_title: str = ""
    _current_step: str = "import"
    _fill_mode: str = "standard"
    _scheduled_mode: bool = False
    if TYPE_CHECKING:
        workbench_state: WorkbenchState

        def _toast(
            self, text: str, level: str = "info", duration: int = 2000, show_progress: bool = False
        ) -> InfoBar | None: ...

        controller: RunController

        def set_fill_mode(self, mode: str, *, emit: bool = True) -> None: ...

    def _set_current_step(self, step_key: str) -> None:
        self._current_step = step_key
        if (sig := getattr(self, "stepChanged", None)) is not None:
            sig.emit(step_key)

    def _step_is_back(self, target_step: str) -> bool:
        return _STEP_ORDER.get(target_step, 0) < _STEP_ORDER.get(self._current_step, 0)

    def _apply_wizard_results(self, entries: list[QuestionEntry], dlg: QuestionWizardBase) -> None:
        def pairs[T](results: dict[int, T]) -> Iterator[tuple[QuestionEntry, T]]:
            for idx, value in results.items():
                if 0 <= idx < len(entries):
                    yield entries[idx], value

        for entry, value in pairs(dlg.get_results()):
            _apply_distribution(entry, value)
        for entry, value in pairs(dlg.get_text_results()):
            entry.texts = value
        for entry, value in pairs(dlg.get_location_results()):
            entry.location_parts = [str(i or "").strip() for i in value[:3]]
        for entry, value in pairs(dlg.get_option_fill_results()):
            _apply_option_fill(entry, value)
        for entry, value in pairs(dlg.get_text_random_modes()):
            entry.text_random_mode = (value or "none") if entry.question_type == "text" else "none"
        for entry, value in pairs(dlg.get_text_random_int_ranges()):
            entry.text_random_int_range = value if entry.question_type == "text" else []
        for entry, value in pairs(dlg.get_ai_flags()):
            entry.ai_enabled = value if entry.question_type in ("text", "multi_text") else False
        for entry, value in pairs(dlg.get_attached_select_results()):
            entry.attached_option_selects = [dict(item) for item in value]
        for entry, value in pairs(dlg.get_multi_text_blank_modes()):
            entry.multi_text_blank_modes = value
        for entry, value in pairs(dlg.get_multi_text_blank_int_ranges()):
            entry.multi_text_blank_int_ranges = value
        for entry, value in pairs(dlg.get_multi_text_blank_ai_flags()):
            entry.multi_text_blank_ai_flags = value
        for entry, value in pairs(dlg.get_dimensions()):
            entry.dimension = value
        for entry, value in pairs(dlg.get_bias_presets()):
            if isinstance(value, list):
                cast(_MatrixBias, entry).psycho_bias = value
            else:
                entry.psycho_bias = value

    def _open_snapshot_run_setup(self, *, is_back: bool) -> None:
        cfg = self.workbench_state.snapshot()
        title = cfg.survey_title or self._survey_title
        if bool(getattr(self, "_scheduled_mode", False)):
            count = sum(
                1
                for r in list(getattr(cfg, "scheduled_prefill_rules", []) or [])
                if r.get("keyword") and r.get("answer")
            )
            self.open_run_setup_step(title, count, is_back=is_back, scheduled_mode=True)
            return
        self.open_run_setup_step(title, len(cfg.question_entries or []), is_back=is_back)

    def close_inline_question_wizard(self, *, return_home: bool = True) -> None:
        panel = self._inline_wizard
        self._inline_wizard = None
        if panel is not None:
            if self.wizard_host is not None and (layout := self.wizard_host.layout()) is not None:
                layout.removeWidget(panel)
            search_slot = getattr(self, "question_search_slot", None)
            if search_slot is not None and search_slot.layout() is not None:
                search_edit = getattr(panel, "_search_edit", None)
                if search_edit is not None and isValid(search_edit):
                    search_slot.layout().removeWidget(search_edit)
                    search_edit.setParent(panel)
            try:
                if isValid(panel):
                    panel.hide()
                    panel.deleteLater()
            except Exception:
                pass
        if return_home and self.main_stack is not None and self.home_view is not None:
            self.main_stack.setCurrentWidget(self.home_view, isBack=True)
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
            self.open_run_setup_step(self._survey_title, len(self.workbench_state.get_entries()))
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
            self.run_setup_panel.set_reverse_fill_mode(is_reverse, int(effective_target or 0))
        self.run_setup_panel.set_survey_summary(survey_title, question_count)
        self.run_setup_panel.render_runtime_snapshot(self.controller.get_runtime_snapshot())
        self.main_stack.setCurrentWidget(self.run_setup_host, isBack=is_back)
        self._set_current_step("run_setup")

    def open_execution_step(self) -> None:
        if self.main_stack is not None and self.execution_host is not None:
            self.main_stack.setCurrentWidget(self.execution_host, isBack=False)
            self._set_current_step("execution")

    def return_to_run_setup_step(self) -> None:
        if self.main_stack is None or self.run_setup_host is None:
            self.return_to_home_view()
            return
        cfg = self.workbench_state.snapshot()
        if (
            not bool(getattr(self, "_scheduled_mode", False))
            and not list(cfg.question_entries or [])
            and getattr(self, "scheduled_prefill_host", None)
        ):
            self.open_scheduled_prefill_step(is_back=True)
            return
        self._open_snapshot_run_setup(is_back=True)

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
        elif self._fill_mode == "reverse_fill":
            self.navigate_to_step("questions")
        else:
            self.open_strategy_step(is_back=True)

    def _reopen_inline_wizard_from_strategy(self) -> None:
        self._ensure_inline_wizard_open(is_back=True)

    def _ensure_inline_wizard_open(self, *, is_back: bool) -> None:
        entries = self.workbench_state.get_entries()
        info = self.workbench_state.entry_questions_info or []
        if not entries:
            self._toast("当前没有可编辑的题目", "warning")
            self.return_to_home_view()
            return
        self.open_inline_question_wizard(
            entries,
            info,
            self._survey_title or "",
            on_finished=lambda ok: (
                self.workbench_state.set_questions(info, entries) if ok else None
            ),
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
        elif step_key == "questions":
            if bool(getattr(self, "_scheduled_mode", False)):
                self.open_scheduled_prefill_step(is_back=is_back)
            elif self._fill_mode == "reverse_fill":
                if self.main_stack is not None and self.question_step_host is not None:
                    self.set_fill_mode("reverse_fill", emit=False)
                    self.main_stack.setCurrentWidget(self.question_step_host, isBack=is_back)
                    self._set_current_step("questions")
            else:
                self._ensure_inline_wizard_open(is_back=is_back)
        elif step_key == "strategy":
            if (
                not bool(getattr(self, "_scheduled_mode", False))
                and self._fill_mode != "reverse_fill"
            ):
                self.open_strategy_step(is_back=is_back)
        elif step_key == "run_setup":
            self._open_snapshot_run_setup(is_back=is_back)
        elif step_key == "execution":
            self.open_execution_step()

    def _wizard_common_kwargs(
        self, survey_title: str | None
    ) -> tuple[str, bool, MediaFetcher | None]:
        title = survey_title if survey_title is not None else self._survey_title
        reliability = (
            self.run_setup_panel.get_reliability_mode_enabled()
            if self.run_setup_panel is not None
            else True
        )
        return title, reliability, getattr(self.controller, "fetch_question_media", None)

    def open_inline_question_wizard(
        self,
        entries: list[QuestionEntry],
        info: Sequence[SurveyQuestionMeta | dict[str, object]],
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
        if (
            self.wizard_host is None
            or self.main_stack is None
            or (layout := self.wizard_host.layout()) is None
        ):
            accepted = self.run_question_wizard(entries, info, survey_title)
            if callable(on_finished):
                on_finished(accepted)
            return

        self.close_inline_question_wizard(return_home=False)
        title, reliability, media_fetcher = self._wizard_common_kwargs(survey_title)
        panel = QuestionWizardPanel(
            entries,
            info,
            title,
            parent=self.wizard_host,
            reliability_mode_enabled=reliability,
            media_fetcher=media_fetcher,
        )
        self._inline_wizard = panel
        layout.addWidget(panel)
        search_slot = getattr(self, "question_search_slot", None)
        search_edit = getattr(panel, "_search_edit", None)
        if search_slot is not None and search_slot.layout() is not None and search_edit is not None:
            search_edit.setParent(search_slot)
            search_slot.layout().addWidget(search_edit)
            search_slot.show()
        if getattr(self, "question_mode_stack", None) is not None:
            self.question_mode_stack.setCurrentWidget(self.wizard_host)
        self.main_stack.setCurrentWidget(
            self.question_step_host or self.wizard_host, isBack=is_back
        )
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
        info: Sequence[SurveyQuestionMeta | dict[str, object]],
        survey_title: str | None = None,
    ) -> bool:
        if not entries:
            self._toast("请先解析问卷或载入配置", "warning")
            return False
        title, reliability, media_fetcher = self._wizard_common_kwargs(survey_title)
        dlg = QuestionWizardDialog(
            entries,
            info,
            title,
            parent=self,
            reliability_mode_enabled=reliability,
            media_fetcher=media_fetcher,
        )
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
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
