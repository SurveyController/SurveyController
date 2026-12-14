from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    HorizontalSeparator,
    ProgressBar,
    setCustomStyleSheet,
    themeColor,
)

from software.network.config import PROXY_SOURCE_DEFAULT
from software.ui.dialogs.quota_redeem import (
    SHOP_HINT,
    SHOP_TITLE,
    configure_shop_button,
)
from software.ui.helpers.proxy_access import (
    PROXY_SOURCE_BENEFIT,
    format_quota_value,
    has_unknown_local_quota,
)
from software.ui.helpers.theme_style import (
    apply_error_text_color,
    apply_muted_text_color,
    apply_text_color,
    apply_warning_text_color,
)
from software.ui.pages.workbench.shared.layout_helpers import (
    hbox,
    make_button,
    populate_combo,
    vbox,
)

CONTROL_WIDTH = 168
CONTROL_HEIGHT = 32
_CENTERED_TEXT = (
    "PushButton[hasIcon=true], ComboBox {"
    " text-align: center; padding-left: 36px; padding-right: 36px; }"
)


class PaidProxyOptions(QWidget):
    """默认和限时福利共用账户、购买入口及兑换入口。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.needs_account = False
        self.exhausted = False
        self.balanceLabel = BodyLabel("", self)
        self.balanceLabel.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.totalLabel = BodyLabel("", self)
        apply_muted_text_color(self.totalLabel)
        self.progress = ProgressBar(self)
        self.progress.setRange(0, 100)
        self.buyButton = make_button("前往购买", self, fixed_width=CONTROL_WIDTH)
        configure_shop_button(self.buyButton)
        self.redeemButton = make_button("输入卡密", self, fixed_width=CONTROL_WIDTH)
        self.lineCombo = populate_combo(
            ComboBox(self),
            (("默认", PROXY_SOURCE_DEFAULT), ("限时福利", PROXY_SOURCE_BENEFIT)),
            fixed_width=CONTROL_WIDTH,
        )
        for control in (self.lineCombo, self.buyButton, self.redeemButton):
            control.setFixedHeight(CONTROL_HEIGHT)
            setCustomStyleSheet(control, _CENTERED_TEXT, _CENTERED_TEXT)
        self.lineCombo.setAccessibleName("代理线路")

        ratio = hbox(spacing=4, items=(self.balanceLabel, self.totalLabel))
        numbers = hbox(spacing=8, items=(BodyLabel("剩余额度", self), ratio, None))
        balance = vbox(spacing=6, items=(numbers, self.progress))
        purchase = self._option_row(SHOP_TITLE, SHOP_HINT, self.buyButton)
        redeem = self._option_row("卡密兑换", "已有卡密可直接兑换", self.redeemButton)
        line = self._option_row("代理线路", "默认与限时福利共用额度", self.lineCombo)
        vbox(
            self,
            margins=0,
            spacing=10,
            items=(
                HorizontalSeparator(self),
                balance,
                HorizontalSeparator(self),
                purchase,
                HorizontalSeparator(self),
                redeem,
                HorizontalSeparator(self),
                line,
                HorizontalSeparator(self),
            ),
        )

    def _option_row(self, title: str, hint: str, control: QWidget):
        caption = CaptionLabel(hint, self)
        apply_muted_text_color(caption)
        labels = vbox(spacing=2, items=(BodyLabel(title, self), caption))
        return hbox(spacing=12, items=(labels, None, control))

    def refresh(self, snapshot: dict[str, float | bool]) -> None:
        self.needs_account = snapshot.get("has_valid_user_id") is False
        self.exhausted = False
        total_value = snapshot.get("total_quota")
        remaining_value = snapshot.get("remaining_quota")
        if (
            not snapshot.get("authenticated")
            or has_unknown_local_quota(snapshot)
            or total_value is None
            or remaining_value is None
        ):
            self.balanceLabel.hide()
            self.totalLabel.setText("待兑换" if self.needs_account else "待校验")
            self.progress.setAccessibleName(self.totalLabel.text())
            self.progress.setValue(0)
            self.progress.setPaused(True)
            self.progress.setError(False)
            return

        total = max(0.0, float(total_value))
        remaining = max(0.0, float(remaining_value))
        remaining = min(total, remaining) if total else remaining
        percent = remaining / total * 100 if total else 0
        self.exhausted = remaining <= 0
        self.balanceLabel.show()
        self.balanceLabel.setText(format_quota_value(remaining))
        total_text = format_quota_value(total)
        self.balanceLabel.setMinimumWidth(
            self.balanceLabel.fontMetrics().horizontalAdvance(total_text)
        )
        self.totalLabel.setText(f"/ {total_text}" if total else "待兑换")
        self.progress.setPaused(False)
        self.progress.setError(percent <= 5)
        self.progress.setValue(round(percent))
        self.progress.setAccessibleName(f"剩余额度 {percent:.0f}%")
        if percent <= 5:
            apply_error_text_color(self.balanceLabel)
            colors = ("#C42B1C", "#FF6B6B")
        elif percent <= 20:
            apply_warning_text_color(self.balanceLabel)
            colors = ("#D46B08", "#FFB74D")
        else:
            colors = (themeColor().name(), "#76AAFF")
            apply_text_color(self.balanceLabel, *colors)
        self.progress.setCustomBarColor(QColor(colors[0]), QColor(colors[1]))
