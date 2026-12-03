from __future__ import annotations

from PySide6.QtWidgets import QWidget

from software.ui.pages.workbench.dashboard.execution_panel import DashboardExecutionPanel
from software.ui.shell.top_fluent_window import TopFluentWindow
from software.ui.shell.wizard_step_bar import STEP_BAR_HEIGHT, WizardStepBar


def test_wizard_step_bar_enforces_unlock_and_lock_constraints(qtbot) -> None:
    bar = WizardStepBar()
    qtbot.addWidget(bar)
    requested: list[str] = []
    bar.stepRequested.connect(requested.append)

    assert bar.height() == STEP_BAR_HEIGHT
    assert bar.current_step() == "import"
    assert bar.step_button("import").isEnabled()
    assert not bar.step_button("questions").isEnabled()
    assert not bar.step_button("strategy").isEnabled()
    assert not bar.step_button("run_setup").isEnabled()
    assert not bar.step_button("execution").isEnabled()

    bar.set_unlocked_steps(["import", "questions", "strategy", "run_setup"])
    assert bar.step_button("questions").isEnabled()
    assert bar.step_button("strategy").isEnabled()
    assert bar.step_button("run_setup").isEnabled()
    assert not bar.step_button("execution").isEnabled()

    bar.step_button("strategy").click()
    assert requested == ["strategy"]

    bar.set_current_step("execution")
    bar.set_navigation_locked(True)
    assert bar.step_button("execution").isEnabled()
    assert not bar.step_button("import").isEnabled()
    assert not bar.step_button("questions").isEnabled()


def test_top_fluent_window_switches_workbench_and_auxiliary_pages(qtbot) -> None:
    window = TopFluentWindow()
    qtbot.addWidget(window)
    workbench = QWidget(window)
    settings_page = QWidget(window)

    assert window.header_stack.height() == STEP_BAR_HEIGHT
    assert window.step_bar.height() == STEP_BAR_HEIGHT
    assert window.aux_header.height() == STEP_BAR_HEIGHT
    assert not hasattr(window.top_title_bar, "config_btn")

    window.set_workbench_widget(workbench)
    assert window.stackedWidget.currentWidget() is workbench
    assert window.header_stack.currentWidget() is window.step_bar

    window.register_auxiliary_page(settings_page, "设置")
    window.switchTo(settings_page)
    assert window.stackedWidget.currentWidget() is settings_page
    assert window.header_stack.currentWidget() is window.aux_header
    assert window.aux_header.title_label.text() == "设置"

    window.aux_header.back_btn.click()
    assert window.stackedWidget.currentWidget() is workbench
    assert window.header_stack.currentWidget() is window.step_bar


def test_execution_panel_embeds_logs_and_switches_tabs(qtbot) -> None:
    panel = DashboardExecutionPanel()
    qtbot.addWidget(panel)

    assert panel.detail_stack.currentWidget() is panel._sessions_scroll
    assert not panel.export_log_btn.isVisible()

    panel.show_logs_tab()
    assert panel.detail_stack.currentWidget() is panel.log_panel
    assert not panel.export_log_btn.isHidden()

    panel.show_sessions_tab()
    assert panel.detail_stack.currentWidget() is panel._sessions_scroll
    assert panel.export_log_btn.isHidden()

    panel.cleanup()
    assert panel.log_panel._listener_id == 0
