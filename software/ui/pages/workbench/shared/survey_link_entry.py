from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon, LineEdit, PrimaryPushButton, PushButton, TitleLabel

from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.widgets.paste_only_menu import PasteOnlyMenu


@dataclass(frozen=True)
class SurveyLinkEntryParts:
    container: QWidget
    layout: QVBoxLayout
    url_edit: LineEdit
    qr_btn: PushButton
    parse_btn: PrimaryPushButton
    paste_only_menu: PasteOnlyMenu
    title_label: TitleLabel | None = None


def build_survey_link_entry(
    parent: QWidget,
    *,
    placeholder: str,
    parse_button_text: str,
    parse_button_min_width: int,
    title_text: str | None = None,
) -> tuple[QHBoxLayout, SurveyLinkEntryParts]:
    entry_row = QHBoxLayout()
    entry_row.setContentsMargins(0, 0, 0, 0)
    entry_row.addStretch(1)

    container = QWidget(parent)
    container.setAcceptDrops(True)
    container.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    apply_transparent_surface(container, borderless=True)
    container.setMaximumWidth(760)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(20)

    title_label = None
    if title_text:
        title_label = TitleLabel(title_text, container)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title_label)

    url_edit = LineEdit(container)
    url_edit.setPlaceholderText(placeholder)
    url_edit.setClearButtonEnabled(True)
    url_edit.setAcceptDrops(True)
    url_edit.setFixedHeight(50)
    url_font = url_edit.font()
    url_font.setPointSize(11)
    url_edit.setFont(url_font)
    paste_only_menu = PasteOnlyMenu(container)
    url_edit.installEventFilter(paste_only_menu)
    layout.addWidget(url_edit)

    action_row = QHBoxLayout()
    action_row.setContentsMargins(0, 0, 0, 0)
    action_row.setSpacing(16)
    action_row.addStretch(1)

    qr_btn = PushButton(FluentIcon.QRCODE, "上传二维码", container)
    qr_btn.setFixedHeight(44)
    qr_btn.setMinimumWidth(148)
    qr_btn.setIconSize(QSize(18, 18))
    qr_btn.setToolTip("上传问卷二维码图片")
    install_tooltip_filter(qr_btn)
    action_row.addWidget(qr_btn)

    parse_btn = PrimaryPushButton(FluentIcon.PLAY, parse_button_text, container)
    parse_btn.setFixedHeight(44)
    parse_btn.setMinimumWidth(parse_button_min_width)
    parse_btn.setIconSize(QSize(18, 18))
    action_row.addWidget(parse_btn)
    action_row.addStretch(1)
    layout.addLayout(action_row)

    entry_row.addWidget(container, 8)
    entry_row.addStretch(1)
    return entry_row, SurveyLinkEntryParts(
        container=container,
        layout=layout,
        url_edit=url_edit,
        qr_btn=qr_btn,
        parse_btn=parse_btn,
        paste_only_menu=paste_only_menu,
        title_label=title_label,
    )
