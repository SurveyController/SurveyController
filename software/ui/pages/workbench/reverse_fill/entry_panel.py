from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    TitleLabel,
    TransparentPushButton,
)

from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.widgets.paste_only_menu import PasteOnlyMenu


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
        viewport = scroll.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
            viewport.setStyleSheet("background: transparent;")

        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch(1)

        entry_row = QHBoxLayout()
        entry_row.setContentsMargins(0, 0, 0, 0)
        entry_row.addStretch(1)

        entry_container = QWidget(inner)
        entry_container.setAcceptDrops(True)
        entry_container.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        entry_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        entry_container.setAutoFillBackground(False)
        entry_container.setStyleSheet("background: transparent; border: none;")
        entry_container.setMaximumWidth(760)
        entry_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        entry_layout = QVBoxLayout(entry_container)
        entry_layout.setContentsMargins(0, 0, 0, 0)
        entry_layout.setSpacing(20)

        title_label = TitleLabel("Excel 反填", entry_container)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        entry_layout.addWidget(title_label)

        url_edit = LineEdit(entry_container)
        url_edit.setPlaceholderText("在此拖入/粘贴问卷星二维码图片或输入问卷链接")
        url_edit.setClearButtonEnabled(True)
        url_edit.setAcceptDrops(True)
        url_edit.setFixedHeight(50)
        url_font = url_edit.font()
        url_font.setPointSize(11)
        url_edit.setFont(url_font)
        paste_only_menu = PasteOnlyMenu(entry_container)
        url_edit.installEventFilter(paste_only_menu)
        entry_layout.addWidget(url_edit)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(16)
        action_row.addStretch(1)

        qr_btn = PushButton(FluentIcon.QRCODE, "上传二维码", entry_container)
        qr_btn.setFixedHeight(44)
        qr_btn.setMinimumWidth(148)
        qr_btn.setIconSize(QSize(18, 18))
        qr_btn.setToolTip("上传问卷二维码图片")
        install_tooltip_filter(qr_btn)
        action_row.addWidget(qr_btn)

        parse_btn = PrimaryPushButton(FluentIcon.PLAY, "解析问卷", entry_container)
        parse_btn.setFixedHeight(44)
        parse_btn.setMinimumWidth(160)
        parse_btn.setIconSize(QSize(18, 18))
        action_row.addWidget(parse_btn)

        action_row.addStretch(1)
        entry_layout.addLayout(action_row)

        continue_row = QHBoxLayout()
        continue_row.setContentsMargins(0, 0, 0, 0)
        continue_row.addStretch(1)
        continue_btn = TransparentPushButton(FluentIcon.RIGHT_ARROW, "", entry_container)
        continue_btn.hide()
        continue_btn.clicked.connect(self.continueRequested.emit)
        continue_row.addWidget(continue_btn)
        continue_row.addStretch(1)
        entry_layout.addLayout(continue_row)

        self.entry_container = entry_container
        self.title_label = title_label
        self.url_edit = url_edit
        self.qr_btn = qr_btn
        self.parse_btn = parse_btn
        self.continue_btn = continue_btn
        self._paste_only_menu = paste_only_menu

        entry_row.addWidget(entry_container, 8)
        entry_row.addStretch(1)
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
