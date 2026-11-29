import os
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QBoxLayout,
    QSizePolicy,
)
from qfluentwidgets import (
    ScrollArea,
    TitleLabel,
    BodyLabel,
    CaptionLabel,
    CardWidget,
    StrongBodyLabel,
    ImageLabel,
)
from software.app.runtime_paths import get_resource_path
from software.ui.helpers.theme_style import (
    apply_accent_text_color,
    apply_brand_accent_bar_style,
    apply_font,
    apply_media_frame_style,
    apply_muted_text_color,
    apply_transparent_scroll_area,
    apply_transparent_surface,
)


class DonatePage(ScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QWidget(self)
        self.view.setObjectName("view")
        apply_transparent_surface(self.view)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        apply_transparent_scroll_area(self)
        self._compact = False
        self._qr_items = []
        self._build_ui()

    def _build_ui(self):
        host_layout = QHBoxLayout(self.view)
        host_layout.setContentsMargins(20, 16, 20, 20)
        host_layout.addStretch(1)

        container = QWidget(self.view)
        apply_transparent_surface(container)
        container.setMaximumWidth(860)
        container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        host_layout.addWidget(container, 1000)
        host_layout.addStretch(1)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 8, 0, 16)
        layout.setSpacing(16)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        title = TitleLabel("支持作者", self)
        layout.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)

        desc = BodyLabel("如果这个项目对你有帮助，欢迎请作者喝杯奶茶~", self)
        apply_muted_text_color(desc)
        layout.addWidget(desc, 0, Qt.AlignmentFlag.AlignHCenter)

        layout.addSpacing(10)

        self.qr_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.qr_row.setSpacing(16)
        self.qr_row.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        wechat_path = get_resource_path("assets/WeDonate.png")
        alipay_path = get_resource_path("assets/AliDonate.jpg")

        self.qr_row.addWidget(
            self._build_qr_card("微信赞赏", wechat_path, "微信扫一扫", brand_color="#07C160")
        )
        self.qr_row.addWidget(
            self._build_qr_card("支付宝", alipay_path, "支付宝扫一扫", brand_color="#1677FF")
        )

        layout.addLayout(self.qr_row)

        layout.addSpacing(16)

        thanks = BodyLabel("感谢每一位支持者，你们的鼓励是我持续更新的动力！", self)
        apply_muted_text_color(thanks)
        layout.addWidget(thanks, 0, Qt.AlignmentFlag.AlignHCenter)

        layout.addStretch(1)

        self._update_layout()

    def _build_qr_card(
        self,
        title: str,
        qr_path: str,
        tip_text: str,
        brand_color: Optional[str] = None,
    ) -> CardWidget:
        card = CardWidget(self)

        main_layout = QHBoxLayout(card)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        if brand_color:
            accent_bar = QWidget(card)
            accent_bar.setFixedWidth(4)
            apply_brand_accent_bar_style(accent_bar, brand_color)
            main_layout.addWidget(accent_bar)

        content_widget = QWidget(card)
        card_layout = QVBoxLayout(content_widget)
        card_layout.setContentsMargins(24, 20, 24, 20)
        card_layout.setSpacing(10)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        main_layout.addWidget(content_widget)

        title_label = StrongBodyLabel(title, content_widget)
        if brand_color:
            apply_accent_text_color(title_label, brand_color)
            apply_font(title_label, bold=True)
        card_layout.addWidget(title_label, 0, Qt.AlignmentFlag.AlignHCenter)

        qr_label = ImageLabel(content_widget)
        qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        apply_media_frame_style(qr_label, padding=4, radius=8, alpha=0.15)
        pixmap = QPixmap(qr_path) if os.path.exists(qr_path) else None
        if pixmap and not pixmap.isNull():
            self._qr_items.append((qr_label, pixmap))
        else:
            qr_label.setText(f"二维码未找到\n{os.path.basename(qr_path)}")
        card_layout.addWidget(qr_label, 0, Qt.AlignmentFlag.AlignHCenter)

        tip = CaptionLabel(tip_text, content_widget)
        apply_muted_text_color(tip, subtle=True)
        card_layout.addWidget(tip, 0, Qt.AlignmentFlag.AlignHCenter)

        return card

    def resizeEvent(self, arg__1):
        super().resizeEvent(arg__1)
        self._update_layout()

    def _update_layout(self):
        compact = self.viewport().width() < 720
        if compact != self._compact:
            self._compact = compact
            self.qr_row.setDirection(
                QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
            )
        self._apply_qr_pixmaps()

    def _apply_qr_pixmaps(self):
        base_width = 200 if self._compact else 240
        for label, pixmap in self._qr_items:
            if pixmap.isNull():
                continue
            ratio = pixmap.height() / pixmap.width() if pixmap.width() else 1
            height = max(160, int(base_width * ratio))
            label.setFixedSize(base_width, height)
            label.setPixmap(
                pixmap.scaled(
                    label.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
