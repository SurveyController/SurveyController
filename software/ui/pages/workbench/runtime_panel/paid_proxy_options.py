from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    ProgressBar,
    themeColor,
)
from qfluentwidgets.components.settings.expand_setting_card import GroupSeparator

from software.network.config import PROXY_SOURCE_DEFAULT
from software.ui.dialogs.quota_redeem import configure_shop_button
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

CONTROL_WIDTH = 180
CONTROL_HEIGHT = 32
ACTION_BUTTON_WIDTH = 112
ROW_MIN_HEIGHT = 56
ROW_MARGINS = (48, 12, 48, 12)


def make_group_row(parent: QWidget, *, min_height: int = ROW_MIN_HEIGHT) -> QWidget:
    row = QWidget(parent)
    row.setMinimumHeight(min_height)
    return row


class PaidProxyOptions(QWidget):
    """默认和限时福利共用账户、购买入口及兑换入口。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.needs_account = False
        self.exhausted = False

        self.quotaRow = make_group_row(self, min_height=64)
        self.balanceLabel = BodyLabel("", self.quotaRow)
        self.balanceLabel.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.totalLabel = BodyLabel("", self.quotaRow)
        apply_muted_text_color(self.totalLabel)
        self.progress = ProgressBar(self.quotaRow)
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(220)

        self.buyButton = make_button("购买卡密", self.quotaRow, fixed_width=ACTION_BUTTON_WIDTH)
        self.buyButton.setFixedHeight(CONTROL_HEIGHT)
        configure_shop_button(self.buyButton)
        self.redeemButton = make_button("兑换卡密", self.quotaRow, fixed_width=ACTION_BUTTON_WIDTH)
        self.redeemButton.setFixedHeight(CONTROL_HEIGHT)

        ratio = hbox(spacing=4, items=(self.balanceLabel, self.totalLabel))
        quota_header = hbox(spacing=10, items=(BodyLabel("剩余额度", self.quotaRow), ratio, None))
        quota_info = vbox(spacing=6, items=(quota_header, self.progress))
        quota_actions = hbox(spacing=8, items=(self.buyButton, self.redeemButton))
        hbox(
            self.quotaRow,
            margins=ROW_MARGINS,
            spacing=16,
            items=(quota_info, None, quota_actions),
        )

        self.lineRow = make_group_row(self)
        self.lineCombo = populate_combo(
            ComboBox(self.lineRow),
            (("默认", PROXY_SOURCE_DEFAULT), ("限时福利", PROXY_SOURCE_BENEFIT)),
            fixed_width=CONTROL_WIDTH,
        )
        self.lineCombo.setFixedHeight(CONTROL_HEIGHT)
        self.lineCombo.setAccessibleName("代理线路")
        self.lineCombo.setToolTip("默认与限时福利共用额度")
        hbox(
            self.lineRow,
            margins=ROW_MARGINS,
            spacing=16,
            items=(BodyLabel("代理线路", self.lineRow), None, self.lineCombo),
        )

        vbox(
            self,
            margins=0,
            spacing=0,
            items=(
                GroupSeparator(self),
                self.quotaRow,
                GroupSeparator(self),
                self.lineRow,
            ),
        )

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
