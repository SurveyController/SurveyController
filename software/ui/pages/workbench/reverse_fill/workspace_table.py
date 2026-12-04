from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QTableWidgetItem
from qfluentwidgets import TableWidget

from software.ui.pages.workbench.reverse_fill.logic import ReverseFillPlanItem
from software.ui.pages.workbench.shared.table_helpers import set_table_text

_STATUS_ICON_COLORS = {
    "success": "#16a34a",
    "warning": "#d97706",
    "error": "#dc2626",
    "info": "#2563eb",
}
_STATUS_ICON_CACHE: dict[str, QIcon] = {}


def _status_icon(badge_level: str) -> QIcon:
    normalized = str(badge_level or "info").strip().lower()
    if normalized not in _STATUS_ICON_COLORS:
        normalized = "info"
    cached = _STATUS_ICON_CACHE.get(normalized)
    if cached is not None:
        return cached
    pixmap = QPixmap(14, 14)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(_STATUS_ICON_COLORS[normalized]))
    painter.drawEllipse(2, 2, 10, 10)
    painter.end()
    icon = QIcon(pixmap)
    _STATUS_ICON_CACHE[normalized] = icon
    return icon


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
        table.setIconSize(QSize(14, 14))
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
        item = QTableWidgetItem(label)
        item.setIcon(_status_icon(badge_level))
        item.setData(Qt.ItemDataRole.UserRole, label)
        item.setData(Qt.ItemDataRole.UserRole + 1, badge_level)
        item.setToolTip(label)
        table.setItem(row, column, item)
        return
    if item.text() != label:
        item.setText(label)
        item.setData(Qt.ItemDataRole.UserRole, label)
        item.setToolTip(label)
    if item.data(Qt.ItemDataRole.UserRole + 1) != badge_level:
        item.setIcon(_status_icon(badge_level))
        item.setData(Qt.ItemDataRole.UserRole + 1, badge_level)
