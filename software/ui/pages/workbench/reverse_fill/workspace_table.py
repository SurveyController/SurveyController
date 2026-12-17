from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QFontMetrics, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QTableWidgetItem, QWidget
from qfluentwidgets import BodyLabel, FluentIcon, IconInfoBadge, TableWidget
from qfluentwidgets.common.font import getFont

from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.pages.workbench.reverse_fill.logic import ReverseFillPlanItem
from software.ui.pages.workbench.shared.table_helpers import set_table_text

_MIN_ROW_HEIGHT = 42
_ROW_VERTICAL_PADDING = 18
_CELL_HORIZONTAL_PADDING = 24
_DEFAULT_TYPE_COL_WIDTH = 96
_DEFAULT_STATUS_COL_WIDTH = 108
_TEXT_COLUMNS = (0, 1, 3, 4)


def make_status_badge(level: str, parent: QWidget) -> IconInfoBadge:
    norm = str(level or "").strip().lower()
    if norm == "success":
        return IconInfoBadge.success(FluentIcon.ACCEPT_MEDIUM, parent=parent)
    if norm == "warning":
        return IconInfoBadge.warning(FluentIcon.INFO, parent=parent)
    if norm == "error":
        return IconInfoBadge.error(FluentIcon.CANCEL_MEDIUM, parent=parent)
    return IconInfoBadge.info(FluentIcon.INFO, parent=parent)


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


class ReverseFillMappingTable(TableWidget):
    """反填题目映射表：按比例分配列宽，自动折行并动态计算行高，避免说明列被挤压截断。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._adjusting_columns = False
        self._user_resized_columns = False

        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(["题目", "题型", "状态", "对应列", "说明与建议"])
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
        self.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(340)

        header = self.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(76)
        for col in range(5):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.sectionResized.connect(self._on_section_resized)

    def _on_section_resized(self, _logical_index: int, _old_size: int, _new_size: int) -> None:
        if self._adjusting_columns:
            return
        self._user_resized_columns = True
        self.sync_row_heights()

    def _compute_column_widths(self, available_width: int) -> tuple[int, int, int, int, int]:
        total = max(560, available_width)
        type_w = _DEFAULT_TYPE_COL_WIDTH
        status_w = _DEFAULT_STATUS_COL_WIDTH
        flex = max(356, total - type_w - status_w)
        question_w = max(140, int(flex * 0.28))
        columns_w = max(106, int(flex * 0.20))
        detail_w = flex - question_w - columns_w
        if detail_w < 190:
            deficit = 190 - detail_w
            shrink_q = min(max(0, question_w - 120), deficit)
            question_w -= shrink_q
            deficit -= shrink_q
            shrink_c = min(max(0, columns_w - 92), deficit)
            columns_w -= shrink_c
            detail_w = max(160, flex - question_w - columns_w)
        return question_w, type_w, status_w, columns_w, detail_w

    def sync_column_widths(self, *, force: bool = False) -> None:
        if self._user_resized_columns and not force:
            return
        viewport = self.viewport()
        available = viewport.width() if viewport is not None else 0
        if available <= 0:
            available = max(self.width() - 4, 840)
        widths = self._compute_column_widths(available)
        self._adjusting_columns = True
        try:
            for col, width in enumerate(widths):
                if self.columnWidth(col) != width:
                    self.setColumnWidth(col, width)
        finally:
            self._adjusting_columns = False

    def sync_row_heights(self) -> None:
        row_count = self.rowCount()
        if row_count <= 0:
            return
        fm = QFontMetrics(getFont(13))
        flags = int(
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        col_text_widths = {
            col: max(60, self.columnWidth(col) - _CELL_HORIZONTAL_PADDING) for col in _TEXT_COLUMNS
        }
        for row in range(row_count):
            max_text_h = 0
            for col in _TEXT_COLUMNS:
                item = self.item(row, col)
                text = item.text() if item is not None else ""
                if not text:
                    continue
                rect = fm.boundingRect(QRect(0, 0, col_text_widths[col], 10000), flags, text)
                if rect.height() > max_text_h:
                    max_text_h = rect.height()
            target_h = max(_MIN_ROW_HEIGHT, max_text_h + _ROW_VERTICAL_PADDING)
            if self.rowHeight(row) != target_h:
                self.setRowHeight(row, target_h)

    def sync_layout(self, *, force_columns: bool = False) -> None:
        self.sync_column_widths(force=force_columns)
        self.sync_row_heights()

    def resizeEvent(self, e: QResizeEvent) -> None:
        super().resizeEvent(e)
        self.sync_layout()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.sync_layout()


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
        if vheader is not None and vheader.defaultSectionSize() < _MIN_ROW_HEIGHT:
            vheader.setDefaultSectionSize(_MIN_ROW_HEIGHT)
        table.setRowCount(len(visible_items))
        for row_index, item in enumerate(visible_items):
            set_table_text(table, row_index, 0, item.question_label)
            set_table_text(table, row_index, 1, item.question_type)
            set_status_cell(table, row_index, 2, item.status_label, item.badge_level)
            set_table_text(table, row_index, 3, item.columns_text)
            set_table_text(table, row_index, 4, item.detail_text)
        if isinstance(table, ReverseFillMappingTable):
            table.sync_layout()
        else:
            for row_index, item in enumerate(visible_items):
                line_count = item.detail_text.count("\n") + 1
                target_h = (
                    max(_MIN_ROW_HEIGHT, 22 + line_count * 18)
                    if line_count > 1
                    else _MIN_ROW_HEIGHT
                )
                if table.rowHeight(row_index) != target_h:
                    table.setRowHeight(row_index, target_h)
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
