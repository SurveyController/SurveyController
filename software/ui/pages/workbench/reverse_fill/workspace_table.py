from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QTableWidgetItem, QWidget
from qfluentwidgets import BodyLabel, TableWidget

from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.pages.workbench.reverse_fill.logic import ReverseFillPlanItem
from software.ui.pages.workbench.reverse_fill.workspace_views import make_status_badge
from software.ui.pages.workbench.shared.table_helpers import set_table_text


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

    table.setRowCount(len(visible_items))
    for row_index, item in enumerate(visible_items):
        set_table_text(table, row_index, 0, item.question_label)
        set_table_text(table, row_index, 1, item.question_type)
        set_status_cell(table, row_index, 2, item.status_label, item.badge_level)
        set_table_text(table, row_index, 3, item.columns_text)
        set_table_text(table, row_index, 4, item.detail_text)
    table.resizeRowsToContents()
    for row_index in range(len(visible_items)):
        if table.rowHeight(row_index) < 40:
            table.setRowHeight(row_index, 40)


def set_status_cell(
    table: TableWidget,
    row: int,
    column: int,
    label: str,
    badge_level: str,
) -> None:
    container = QWidget(table)
    apply_transparent_surface(container)
    layout = QHBoxLayout(container)
    layout.setContentsMargins(8, 0, 8, 0)
    layout.setSpacing(6)
    layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
    layout.addWidget(make_status_badge(badge_level, container))
    layout.addWidget(BodyLabel(label, container))
    layout.addStretch(1)

    item = table.item(row, column)
    if item is None:
        item = QTableWidgetItem("")
        table.setItem(row, column, item)
    item.setData(Qt.ItemDataRole.UserRole, label)
    item.setToolTip(label)
    table.setCellWidget(row, column, container)
