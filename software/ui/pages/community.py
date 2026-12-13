import os
import webbrowser
from typing import cast

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ElevatedCardWidget,
    FluentIcon,
    ImageLabel,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
)

from software.app.project_links import REPOSITORY_URL
from software.app.runtime_paths import get_assets_directory
from software.ui.helpers.layout_helpers import (
    make_card_layout,
    make_hbox,
    make_icon_row,
    make_vbox,
    setup_centered_scroll_page,
)
from software.ui.helpers.theme_style import apply_font, apply_muted_text_color
from software.ui.widgets.adaptive_flow_layout import AdaptiveFlowLayout


class CommunityPage(ScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._qq_qr_path = ""
        self.qq_preview_btn: PushButton | None = None
        self._build_ui()

    def _build_ui(self):
        self.view, self.content_widget, cl = setup_centered_scroll_page(
            self, content_margins=(0, 0, 0, 8), spacing=18, align=Qt.AlignmentFlag.AlignTop
        )

        grid_widget = QWidget(self.content_widget)
        card_layout = AdaptiveFlowLayout(grid_widget, minItemWidth=380, hSpacing=16, vSpacing=16)
        card_layout.setContentsMargins(0, 0, 0, 0)

        self.qq_card = self._build_qq_card()
        self.contribute_card = self._build_link_card(
            "参与贡献",
            FluentIcon.DEVELOPER_TOOLS,
            "欢迎参与开发、设计、测试，也欢迎提出改进建议。",
            "仓库主页",
            FluentIcon.GITHUB,
            REPOSITORY_URL,
        )
        self.license_card = self._build_link_card(
            "开源许可",
            FluentIcon.CERTIFICATE,
            "分发程序或修改版本时，必须按 GPL-3.0 要求提供相应源代码，确保接收者获得使用、研究、修改和再分发的自由",
            "查看协议",
            FluentIcon.INFO,
            f"{REPOSITORY_URL}/blob/main/LICENSE",
            highlight="GPL-3.0",
        )
        for card in (self.qq_card, self.contribute_card, self.license_card):
            card_layout.addWidget(card)
        cl.addWidget(grid_widget)

        footer = CaptionLabel("欢迎加入社区，一起让这个项目变得更好", self.content_widget)
        apply_font(footer, px=13)
        apply_muted_text_color(footer, subtle=True)
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addSpacing(16)
        cl.addWidget(footer)
        cl.addStretch(1)

    def _create_grid_card(self, title: str, icon=None) -> tuple[ElevatedCardWidget, QVBoxLayout]:
        card, layout = make_card_layout(
            self.content_widget,
            margins=(20, 20, 20, 20),
            spacing=14,
            align=Qt.AlignmentFlag.AlignTop,
            elevated=True,
        )
        title_label = StrongBodyLabel(title, card)
        apply_font(title_label, px=16, letter_spacing=1.0)
        if icon:
            _, title_layout = make_icon_row(card, icon, title_label, icon_size=24)
        else:
            title_layout = make_hbox(spacing=8)
            title_layout.addWidget(title_label)
            title_layout.addStretch(1)
        layout.addLayout(title_layout)
        return cast(ElevatedCardWidget, card), layout

    def _make_desc_label(self, text: str, parent: QWidget) -> BodyLabel:
        desc = BodyLabel(text, parent)
        desc.setWordWrap(True)
        apply_font(desc, px=13)
        apply_muted_text_color(desc, subtle=True)
        return desc

    def _add_card_action(
        self, layout: QVBoxLayout, parent: QWidget, text: str, icon, on_click
    ) -> PushButton:
        button = PushButton(text, parent)
        button.setIcon(icon)
        button.setFixedHeight(36)
        button.setIconSize(QSize(16, 16))
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        button.setMinimumWidth(max(120, button.sizeHint().width() + 8))
        button.clicked.connect(on_click)
        action_bar = QWidget(parent)
        row = make_hbox(action_bar, spacing=10)
        row.addWidget(button)
        row.addStretch(1)
        layout.addWidget(action_bar)
        return button

    def _build_link_card(
        self,
        title: str,
        icon,
        desc_text: str,
        btn_text: str,
        btn_icon,
        url: str,
        *,
        highlight: str = "",
    ) -> ElevatedCardWidget:
        card, layout = self._create_grid_card(title, icon)
        if highlight:
            highlight_label = StrongBodyLabel(highlight, card)
            apply_font(highlight_label, px=18, letter_spacing=1.0)
            layout.addWidget(highlight_label)
        layout.addWidget(self._make_desc_label(desc_text, card))
        layout.addStretch(1)
        self._add_card_action(layout, card, btn_text, btn_icon, lambda: webbrowser.open(url))
        return card

    def _build_qq_card(self) -> ElevatedCardWidget:
        card, layout = self._create_grid_card("QQ 群交流", FluentIcon.CHAT)
        content_row = make_hbox(spacing=16)

        text_layout = make_vbox(spacing=8)
        text_layout.addWidget(
            self._make_desc_label("加入 QQ 交流群，交流使用问题和建议，查看版本与服务动态。", card)
        )
        text_layout.addStretch(1)
        content_row.addLayout(text_layout, 1)

        self.qq_qr_label = ImageLabel(card)
        self.qq_qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qq_qr_label.setFixedSize(144, 144)
        content_row.addWidget(
            self.qq_qr_label, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        layout.addLayout(content_row)
        layout.addStretch(1)

        self.qq_preview_btn = self._add_card_action(
            layout, card, "打开二维码", FluentIcon.PHOTO, self._open_qq_qr_image
        )
        self._load_qr_image()
        return card

    def _load_qr_image(self):
        try:
            self._qq_qr_path = self._resolve_qq_qr_path()
            if not self._qq_qr_path:
                self._set_missing_qr_state()
                return
            pixmap = QPixmap(self._qq_qr_path)
            if pixmap.isNull():
                self._set_missing_qr_state(disable_button=False)
                return
            scaled = pixmap.scaled(
                144,
                144,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.qq_qr_label.setPixmap(self._round_pixmap(scaled, radius=12))
            if self.qq_preview_btn is not None:
                self.qq_preview_btn.setEnabled(True)
        except Exception:
            self._set_missing_qr_state()

    def _resolve_qq_qr_path(self) -> str:
        assets_dir = get_assets_directory()
        for filename in ("community_qr.png", "community_qr.jpg", "community_qr.jpeg"):
            if os.path.exists(path := os.path.join(assets_dir, filename)):
                return path
        return ""

    def _set_missing_qr_state(self, *, disable_button: bool = True) -> None:
        if disable_button:
            self._qq_qr_path = ""
        self.qq_qr_label.setText("二维码")
        apply_font(self.qq_qr_label, px=12)
        apply_muted_text_color(self.qq_qr_label, subtle=True)
        if self.qq_preview_btn is not None:
            self.qq_preview_btn.setEnabled(not disable_button)

    def _round_pixmap(self, pixmap: QPixmap, radius: int = 8) -> QPixmap:
        if pixmap.isNull():
            return pixmap
        output = QPixmap(pixmap.size())
        output.fill(Qt.GlobalColor.transparent)
        painter = QPainter(output)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(output.rect(), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, pixmap)
        painter.end()
        return output

    def _open_qq_qr_image(self):
        if path := (self._qq_qr_path or self._resolve_qq_qr_path()):
            self._qq_qr_path = path
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
