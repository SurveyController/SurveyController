from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from software.logging.action_logger import log_action

if TYPE_CHECKING:
    from software.ui.helpers.message_bar import InfoBar
    from software.ui.pages.workbench.dashboard.execution_panel import DashboardExecutionPanel
    from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
    from software.ui.pages.workbench.session import WorkbenchRunCoordinator, WorkbenchState


class DashboardRunActionsMixin:
    if TYPE_CHECKING:
        run_coordinator: WorkbenchRunCoordinator | None
        workbench_state: WorkbenchState
        run_setup_panel: DashboardRunSetupPanel
        execution_panel: DashboardExecutionPanel
        _survey_title: str

        def _toast(self, text: str, level: str = "info") -> InfoBar | None: ...
        def open_execution_step(self) -> None: ...

    def _on_start_clicked(self, enable_reverse_fill: bool | None = None) -> None:
        if bool(getattr(self, "_scheduled_mode", False)) and enable_reverse_fill is None:
            start_scheduled = getattr(self, "_start_scheduled_submit_from_run_setup", None)
            if callable(start_scheduled):
                start_scheduled()
                return
        if self.run_coordinator is None:
            log_action(
                "RUN",
                "start_run",
                "start_btn",
                "dashboard",
                result="blocked",
                level=logging.ERROR,
            )
            self._toast("运行编排器未初始化，无法开始执行", "error")
            return
        use_reverse_fill = (
            bool(enable_reverse_fill)
            if enable_reverse_fill is not None
            else (getattr(self, "_fill_mode", "standard") == "reverse_fill")
        )
        effective_target = self.workbench_state.snapshot().target
        if use_reverse_fill:
            rf_page = getattr(self, "reverse_fill_page", None)
            if rf_page is not None:
                from software.ui.pages.workbench.reverse_fill.actions import (
                    prepare_reverse_fill_start_target,
                    validate_reverse_fill_start_url,
                )

                if not validate_reverse_fill_start_url(rf_page):
                    return
                if not prepare_reverse_fill_start_target(rf_page):
                    return
                effective_target = rf_page.current_target_num() or effective_target
        if self.run_coordinator.start(enable_reverse_fill=use_reverse_fill):
            self.execution_panel.reset_for_new_run(effective_target)
            self.open_execution_step()

    def update_question_meta(self, title: str, count: int) -> None:
        self._survey_title = title or ""
        self.run_setup_panel.set_survey_summary(title, count)
