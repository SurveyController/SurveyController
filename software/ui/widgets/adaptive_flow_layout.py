from __future__ import annotations

from math import ceil
from typing import cast

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget


class AdaptiveFlowLayout(QLayout):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        minItemWidth: int = 360,
        hSpacing: int = 16,
        vSpacing: int = 16,
    ):
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._min_item_width = max(1, int(minItemWidth))
        self._h_spacing = max(0, int(hSpacing))
        self._v_spacing = max(0, int(vSpacing))

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem:
        return self._items.pop(index) if 0 <= index < len(self._items) else cast(QLayoutItem, None)

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), testOnly=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, testOnly=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        m = self.contentsMargins()
        pad_w, pad_h = m.left() + m.right(), m.top() + m.bottom()
        if not self._items:
            return QSize(pad_w, pad_h)
        max_w = max(max(self._min_item_width, item.minimumSize().width()) for item in self._items)
        max_h = max(item.minimumSize().height() for item in self._items)
        return QSize(pad_w + max_w, pad_h + max_h)

    def _do_layout(self, rect: QRect, *, testOnly: bool) -> int:
        if not self._items:
            return 0
        m = self.contentsMargins()
        r = QRect(
            rect.x() + m.left(),
            rect.y() + m.top(),
            max(0, rect.width() - m.left() - m.right()),
            max(0, rect.height() - m.top() - m.bottom()),
        )
        cols = (
            max(1, (r.width() + self._h_spacing) // (self._min_item_width + self._h_spacing))
            if r.width() > 0
            else 1
        )
        rows = ceil(len(self._items) / cols)
        item_width = (
            r.width() if cols == 1 else max(1, (r.width() - self._h_spacing * (cols - 1)) // cols)
        )

        row_heights = [0] * rows
        for idx, item in enumerate(self._items):
            row = idx // cols
            row_heights[row] = max(
                row_heights[row], item.sizeHint().height(), item.minimumSize().height()
            )

        y = r.y()
        for row in range(rows):
            x, row_h = r.x(), row_heights[row]
            for col in range(cols):
                idx = row * cols + col
                if idx >= len(self._items):
                    break
                if not testOnly:
                    self._items[idx].setGeometry(QRect(x, y, item_width, row_h))
                x += item_width + self._h_spacing
            y += row_h + (self._v_spacing if row != rows - 1 else 0)
        return (y - r.y()) + m.top() + m.bottom()
