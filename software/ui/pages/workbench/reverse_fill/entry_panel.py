from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon, ScrollArea, TransparentPushButton

from software.ui.helpers.theme_style import apply_transparent_scroll_area
from software.ui.pages.workbench.shared.survey_link_entry import build_survey_link_entry


class ReverseFillEntryPanel(QWidget):
    continueRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 14, 24, 18)

        scroll = ScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(scroll)
        inner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        inner.setAutoFillBackground(False)
        scroll.setWidget(inner)
        scroll.enableTransparentBackground()
        apply_transparent_scroll_area(scroll)

        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch(1)

        entry_row, parts = build_survey_link_entry(
            inner,
            placeholder="在此拖入/粘贴问卷星二维码图片或输入问卷链接",
            parse_button_text="解析问卷",
            parse_button_min_width=160,
            title_text="Excel 反填",
        )

        continue_row = QHBoxLayout()
        continue_row.setContentsMargins(0, 0, 0, 0)
        continue_row.addStretch(1)
        continue_btn = TransparentPushButton(FluentIcon.RIGHT_ARROW, "", parts.container)
        continue_btn.hide()
        continue_btn.clicked.connect(self.continueRequested.emit)
        continue_row.addWidget(continue_btn)
        continue_row.addStretch(1)
        parts.layout.addLayout(continue_row)

        self.entry_container = parts.container
        self.title_label = parts.title_label
        self.url_edit = parts.url_edit
        self.qr_btn = parts.qr_btn
        self.parse_btn = parts.parse_btn
        self.continue_btn = continue_btn
        self._paste_only_menu = parts.paste_only_menu

        layout.addLayout(entry_row)
        layout.addStretch(1)
        outer.addWidget(scroll, 1)

    def entry_widgets(self) -> tuple[QWidget, ...]:
        return (self.entry_container, self.qr_btn, self.url_edit, self.parse_btn)

    def set_ready_survey(self, ready: bool, title: str = "", question_count: int = 0) -> None:
        if not ready:
            self.continue_btn.hide()
            return
        clean_title = str(title or "").strip()
        if clean_title:
            self.continue_btn.setText(f"继续使用「{clean_title}」导入 Excel")
        elif question_count > 0:
            self.continue_btn.setText(f"继续导入 Excel（已解析 {question_count} 题）")
        else:
            self.continue_btn.setText("继续导入 Excel")
        self.continue_btn.show()
