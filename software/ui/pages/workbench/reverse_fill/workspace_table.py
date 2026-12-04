from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QTableWidgetItem, QWidget
from qfluentwidgets import BodyLabel, TableWidget

from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.pages.workbench.reverse_fill.logic import ReverseFillPlanItem
from software.ui.pages.workbench.reverse_fill.workspace_views import make_status_badge
from software.ui.pages.workbench.shared.table_helpers import set_table_text


class _StatusCellWidget(QWidget):
    def __init__(self, label: str, badge_level: str, parent: QWidget) -> None:
        super().__init__(parent)
        apply_transparent_surface(self)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(8, 0, 8, 0)
        self._layout.setSpacing(6)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.badge_level = badge_level
        self.badge = make_status_badge(badge_level, self)
        self.label = BodyLabel(label, self)
        self._layout.addWidget(self.badge)
        self._layout.addWidget(self.label)
        self._layout.addStretch(1)

    def update_status(self, label: str, badge_level: str) -> None:
        if self.label.text() != label:
            self.label.setText(label)
        if self.badge_level != badge_level:
            new_badge = make_status_badge(badge_level, self)
            old_badge = self.badge
            self._layout.replaceWidget(old_badge, new_badge)
            old_badge.deleteLater()
            self.badge = new_badge
            self.badge_level = badge_level


def render_mapping_table_rows(
    table: TableWidget,
    plan_items: Sequence[ReverseFillPlanItem],
    *,
    filter_mode: str,
) -> None:
    if filter_mode == "issues":
        visible_items = [item for item in plan_items if item.is_issue]
    else:
        visible_items = list(plan_items)

    prev_updates = table.updatesEnabled()
    prev_signals = table.blockSignals(True)
    table.setUpdatesEnabled(False)
    try:
        vheader = table.verticalHeader()
        if vheader is not None and vheader.defaultSectionSize() < 40:
            vheader.setDefaultSectionSize(40)
        table.setRowCount(len(visible_items))
        for row_index, item in enumerate(visible_items):
            set_table_text(table, row_index, 0, item.question_label)
            set_table_text(table, row_index, 1, item.question_type)
            set_status_cell(table, row_index, 2, item.status_label, item.badge_level)
            set_table_text(table, row_index, 3, item.columns_text)
            set_table_text(table, row_index, 4, item.detail_text)
            line_count = item.detail_text.count("\n") + 1
            if line_count > 1:
                table.setRowHeight(row_index, max(40, 22 + line_count * 18))
            elif table.rowHeight(row_index) != 40:
                table.setRowHeight(row_index, 40)
    finally:
        table.blockSignals(prev_signals)
        table.setUpdatesEnabled(prev_updates)


def set_status_cell(
    table: TableWidget,
    row: int,
    column: int,
    label: str,
    badge_level: str,
) -> None:
    item = table.item(row, column)
    if item is None:
        item = QTableWidgetItem("")
        table.setItem(row, column, item)
    if item.data(Qt.ItemDataRole.UserRole) != label:
        item.setData(Qt.ItemDataRole.UserRole, label)
        item.setToolTip(label)
    existing = table.cellWidget(row, column)
    if isinstance(existing, _StatusCellWidget):
        existing.update_status(label, badge_level)
        return
    table.setCellWidget(row, column, _StatusCellWidget(label, badge_level, table))
