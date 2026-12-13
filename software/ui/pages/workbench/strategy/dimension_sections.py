from __future__ import annotations

import json
from collections.abc import Sequence
from typing import cast

from PySide6.QtCore import QEvent, QMimeData, QSize, Qt, Signal, Slot
from PySide6.QtGui import QDrag, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QAbstractItemView, QTableWidgetItem, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    HorizontalSeparator,
    StrongBodyLabel,
    TableWidget,
    ToolButton,
    qconfig,
)

from software.app.config import DIMENSION_UNGROUPED
from software.ui.helpers.theme_style import apply_dimension_section_style, apply_muted_text_color
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox

ENTRY_INDEX_ROLE = 0x0100
ENTRY_DRAG_MIME = "application/x-surveycontroller-dimension-entries"


class DimensionEntryTable(TableWidget):
    entriesDropped = Signal(list, object)

    def __init__(self, group_name: str, parent=None):
        super().__init__(parent)
        self.group_name = group_name
        self._build_ui()

    def _build_ui(self) -> None:
        self.setColumnCount(4)
        self.setHorizontalHeaderLabels(["名称", "题号", "题型", "倾向预设"])
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

        self.empty_hint_label = CaptionLabel("将题目拖动到此处以划分维度", self.viewport())
        self.empty_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        apply_muted_text_color(self.empty_hint_label, subtle=True)
        self.empty_hint_label.hide()

        header = self.horizontalHeader()
        header.setSectionResizeMode(0, header.ResizeMode.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, header.ResizeMode.ResizeToContents)

    def set_rows(self, rows: Sequence[dict[str, object]]) -> None:
        self.setRowCount(0)
        for row_index, row in enumerate(rows):
            self.insertRow(row_index)
            self._set_row(row_index, row)
        self._update_height()

    def selected_entry_indices(self) -> list[int]:
        sel = self.selectionModel()
        if sel is None:
            return []
        return sorted(
            {
                val
                for idx in sel.selectedRows()
                if (item := self.item(idx.row(), 0)) is not None
                and isinstance(val := item.data(ENTRY_INDEX_ROLE), int)
                and val >= 0
            }
        )

    def startDrag(self, supportedActions) -> None:
        if not (entry_indices := self.selected_entry_indices()):
            return
        mime = QMimeData()
        mime.setData(ENTRY_DRAG_MIME, json.dumps(entry_indices).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(supportedActions or Qt.DropAction.MoveAction)

    def _accept_drag(self, event) -> None:
        event.acceptProposedAction() if event.mimeData().hasFormat(
            ENTRY_DRAG_MIME
        ) else event.ignore()

    def dragEnterEvent(self, event) -> None:
        self._accept_drag(event)

    def dragMoveEvent(self, event) -> None:
        self._accept_drag(event)

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(ENTRY_DRAG_MIME) or not (
            indices := self._decode_entry_indices(event.mimeData())
        ):
            event.ignore()
            return
        self.entriesDropped.emit(indices, self.group_name)
        event.acceptProposedAction()

    def viewportEvent(self, event) -> bool:
        event_type = event.type()
        if event_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            drag_event = cast(QDragEnterEvent | QDragMoveEvent | QDropEvent, event)
            mime_data = drag_event.mimeData()
            if mime_data is None or not mime_data.hasFormat(ENTRY_DRAG_MIME):
                event.ignore()
                return True
            if event_type == QEvent.Type.Drop:
                if not (indices := self._decode_entry_indices(mime_data)):
                    event.ignore()
                    return True
                self.entriesDropped.emit(indices, self.group_name)
            drag_event.acceptProposedAction()
            return True
        return super().viewportEvent(event)

    def _set_row(self, row_index: int, row: dict[str, object]) -> None:
        title_item = QTableWidgetItem(str(row.get("title") or ""))
        try:
            entry_index = int(str(row.get("entry_index", -1)))
        except Exception:
            entry_index = -1
        title_item.setData(ENTRY_INDEX_ROLE, entry_index)
        self.setItem(row_index, 0, title_item)
        for col, key in ((1, "question_num"), (2, "type_label"), (3, "bias_text")):
            self.setItem(row_index, col, QTableWidgetItem(str(row.get(key) or "")))

    def _update_height(self) -> None:
        row_height = sum(self.rowHeight(i) for i in range(self.rowCount()))
        self.setFixedHeight(
            self.frameWidth() * 2 + self.horizontalHeader().height() + max(row_height, 120) + 10
        )
        is_empty = self.rowCount() == 0
        self.empty_hint_label.setVisible(is_empty)
        if is_empty:
            self._layout_empty_hint()
            self.empty_hint_label.raise_()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._layout_empty_hint()

    def _layout_empty_hint(self) -> None:
        if not self.empty_hint_label.isVisible():
            return
        self.empty_hint_label.adjustSize()
        rect = self.viewport().rect()
        self.empty_hint_label.move(
            max(0, (rect.width() - self.empty_hint_label.width()) // 2),
            max(8, (rect.height() - self.empty_hint_label.height()) // 2),
        )

    @staticmethod
    def _decode_entry_indices(mime_data: QMimeData) -> list[int]:
        raw_data = mime_data.data(ENTRY_DRAG_MIME).data()
        raw = bytes(raw_data) if isinstance(raw_data, (bytes, bytearray)) else b""
        if not raw:
            return []
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return []
        return sorted(
            {i for i in (data if isinstance(data, list) else []) if isinstance(i, int) and i >= 0}
        )


class DimensionSectionWidget(QWidget):
    renameRequested = Signal(str)
    deleteRequested = Signal(str)
    entriesDropped = Signal(list, object)
    addQuestionsRequested = Signal(str)

    def __init__(self, group_name: str, parent=None):
        super().__init__(parent)
        self.group_name = group_name
        self._build_ui()
        self._apply_theme()
        qconfig.themeChangedFinished.connect(self._apply_theme)

    @Slot()
    def _apply_theme(self) -> None:
        apply_dimension_section_style(self)

    def _build_ui(self) -> None:
        is_custom = self.group_name != DIMENSION_UNGROUPED
        self.header = QWidget(self)
        self.header.setObjectName("dimensionSectionHeader")
        self.name_label = StrongBodyLabel(self.group_name, self.header)
        self.meta_label = CaptionLabel("自定义维度" if is_custom else "系统保留组", self.header)
        self.rename_button = ToolButton(self.header)
        self.delete_button = ToolButton(self.header)
        self.count_label = BodyLabel("0 题", self.header)
        self.count_label.setObjectName("countLabel")
        self.separator = HorizontalSeparator(self)
        self.table = DimensionEntryTable(self.group_name, self)
        self.table.entriesDropped.connect(self.entriesDropped.emit)

        for btn, icon, tip, sig in (
            (self.rename_button, FluentIcon.EDIT, "重命名维度", self.renameRequested),
            (self.delete_button, FluentIcon.DELETE, "删除维度", self.deleteRequested),
        ):
            btn.setIcon(icon)
            btn.setIconSize(QSize(14, 14))
            btn.setFixedSize(28, 28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.setVisible(is_custom)
            btn.clicked.connect(lambda _c=False, s=sig: s.emit(self.group_name))

        align_v = Qt.AlignmentFlag.AlignVCenter
        hbox(
            self.header,
            margins=0,
            spacing=12,
            items=(
                self.name_label,
                self.meta_label,
                (self.rename_button, 0, align_v),
                (self.delete_button, 0, align_v),
                None,
                self.count_label,
            ),
        )
        self.add_questions_btn = make_button(
            "添加题目",
            self,
            icon=FluentIcon.ADD,
            on_click=lambda: self.addQuestionsRequested.emit(self.group_name),
        )
        self.add_questions_btn.setVisible(is_custom)

        items = [self.header, self.separator, self.table]
        if is_custom:
            items.append(self.add_questions_btn)
        vbox(self, margins=0, spacing=8, items=items)

    def set_rows(self, rows: Sequence[dict[str, object]]) -> None:
        self.table.set_rows(rows)
        self.count_label.setText(f"{len(rows)} 题")
