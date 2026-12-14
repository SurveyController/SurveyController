from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from software.app.config import SHORTCUTS_SETTING_KEY, app_settings, get_bool_from_qsettings

if TYPE_CHECKING:
    from .page import DashboardPage


class WizardShortcuts(QObject):
    def __init__(self, page: DashboardPage):
        super().__init__(page)
        self.page = page
        self.back = QShortcut(QKeySequence("Alt+Left"), page)
        self.back.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.back.setAutoRepeat(False)
        self.back.activated.connect(self.go_back)
        page.main_stack.currentChanged.connect(self.focus_step)
        page.stepChanged.connect(self.focus_step)
        page.fillModeChanged.connect(self.focus_step)

    def _enabled(self) -> bool:
        return get_bool_from_qsettings(app_settings().value(SHORTCUTS_SETTING_KEY), False)

    def focus_step(self) -> None:
        p = self.page
        self.back.setEnabled(self._enabled())
        if not p.isVisible() or not self.back.isEnabled() or p.config_drawer.isVisible():
            return
        host = p.main_stack.currentWidget()
        target: QWidget | None = None
        if host is p.home_view:
            target = p.url_edit
        elif host is p.scheduled_prefill_host:
            table = p.scheduled_prefill_panel.rules_table
            table.installEventFilter(self)
            if table.rowCount() and table.currentRow() < 0:
                table.setCurrentCell(0, 0)
            target = table if table.rowCount() else p.scheduled_prefill_panel.add_row_btn
        elif host is p.question_step_host:
            if p.current_fill_mode() == "reverse_fill" and p.reverse_fill_page:
                target = p.reverse_fill_page.mapping_table
                target.installEventFilter(self)
            elif p._inline_wizard:
                target = p._inline_wizard._tree_widget
                if target:
                    target.installEventFilter(self)
        elif host is p.strategy_step_host:
            target = p.strategy_next_btn
        elif host is p.run_setup_host:
            target = p.run_setup_panel.target_spin
            if not target.isVisible() or not target.isEnabled():
                target = p.run_setup_panel.back_btn
        if target:
            target.setFocus(Qt.FocusReason.TabFocusReason)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.KeyPress or not isinstance(event, QKeyEvent):
            return False
        p = self.page
        wizard = p._inline_wizard
        if (
            wizard
            and watched is wizard._tree_widget
            and not event.modifiers()
            and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down)
            and self._enabled()
        ):
            wizard._step_question(1 if event.key() == Qt.Key.Key_Down else -1)
            return True
        return self.handle(event)

    def go_back(self) -> None:
        p = self.page
        if not self._enabled() or QApplication.activePopupWidget() or p.config_drawer.isVisible():
            return
        host = p.main_stack.currentWidget()
        if host is p.question_step_host:
            if p.current_fill_mode() == "standard" and p._inline_wizard:
                p._inline_wizard.reject()
            else:
                p.return_to_home_view()
        elif host is p.scheduled_prefill_host:
            p.scheduled_prefill_panel.back_btn.click()
        elif host is p.strategy_step_host:
            p.strategy_back_btn.click()
        elif host is p.run_setup_host:
            p.run_setup_panel.back_btn.click()

    def handle(self, event: QKeyEvent) -> bool:
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        )
        p = self.page
        if not enter or event.isAutoRepeat() or not self._enabled():
            return False
        if QApplication.activePopupWidget() or p.config_drawer.isVisible():
            return False
        host = p.main_stack.currentWidget()
        focus = p.focusWidget()
        if host is None or not focus or not host.isAncestorOf(focus):
            return False
        if host in (p.run_setup_host, p.execution_host):
            return False
        if isinstance(focus, QPushButton):
            focus.click()
        elif focus is p.url_edit:
            p.parse_btn.click()
        elif focus is p.scheduled_prefill_panel.rules_table:
            p.scheduled_prefill_panel.start_btn.click()
        elif p._inline_wizard and focus is p._inline_wizard._tree_widget:
            p._inline_wizard.accept()
        elif p.reverse_fill_page and focus is p.reverse_fill_page.mapping_table:
            p.reverse_fill_page.start_btn.click()
        else:
            return False
        return True
