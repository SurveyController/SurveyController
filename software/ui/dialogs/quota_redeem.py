from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Coroutine
from concurrent.futures import Future

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QPushButton, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBarPosition,
    LineEdit,
    MessageBox,
    MessageBoxBase,
    PushSettingCard,
    StrongBodyLabel,
    SubtitleLabel,
)

from software.app.runtime_paths import get_resource_path
from software.ui.helpers.layout_helpers import (
    make_card_layout,
    make_icon_row,
    make_spinner,
)
from software.ui.helpers.message_bar import InfoBar
from software.ui.helpers.proxy_access import (
    RandomIPAuthError,
    format_quota_value,
    format_random_ip_error,
    get_session_snapshot,
    has_authenticated_session,
    redeem_card_async,
)
from software.ui.helpers.qfluent_compat import QFluentCompat
from software.ui.helpers.theme_style import apply_font, apply_muted_text_color

SHOP_TITLE = "购买额度卡密"
SHOP_HINT = "大学生可申请学生优惠"

_REDEEM_ERROR_MESSAGES = {
    "redeem_card_code_required": "卡密不能为空",
    "invalid_redeem_card_code": "卡密格式错误，复制错了？",
    "redeem_card_not_found": "该卡密不存在，请检查是否输错",
    "redeem_card_already_redeemed": "这张卡密已经被兑换过了",
}
type _RedeemResult = dict[str, str | float | bool]


def _show_dialog_bar(parent, level: str, message: str, duration: int) -> None:
    getattr(InfoBar, level)(
        "", message, parent=parent, position=InfoBarPosition.TOP, duration=duration
    )


def open_quota_shop() -> bool:
    return QDesktopServices.openUrl(QUrl("https://wzyp.cn/shop/surveycontroller"))


def configure_shop_button(button: QPushButton) -> None:
    if (icon := load_shop_icon()) is not None:
        button.setIcon(icon)
    button.setToolTip("在浏览器中打开购买页面")
    button.clicked.connect(open_quota_shop)


class QuotaRedeemDialog(MessageBoxBase):
    _redeemFinished = Signal(bool, object)
    _SHOP_ICON_PATH = "assets/pay_ldxp_favicon.ico"

    def __init__(
        self,
        parent=None,
        *,
        submit_async_task: Callable[
            [str, Callable[[], Coroutine[object, object, _RedeemResult]]], Future[_RedeemResult]
        ],
        redeem_only: bool = False,
    ) -> None:
        super().__init__(parent)
        self._submit_async_task = submit_async_task
        self._redeeming = False
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        title = "输入卡密" if redeem_only else "获取随机 IP 额度"
        self.setWindowTitle(title)
        self.widget.setFixedWidth(440 if redeem_only else 520)
        if not redeem_only:
            self.widget.setMinimumHeight(340)
        self._redeemFinished.connect(self._on_redeem_finished, Qt.ConnectionType.QueuedConnection)

        self.titleRow = QWidget(self.widget)
        self.heroLabel = SubtitleLabel(title, self.titleRow)
        self.heroIcon, _ = make_icon_row(
            self.titleRow,
            FluentIcon.TAG if redeem_only else FluentIcon.GLOBE,
            self.heroLabel,
            icon_size=22,
            spacing=10,
            layout_parent=self.titleRow,
        )

        self.accountHintLabel = CaptionLabel("", self.widget)
        self.accountHintLabel.setWordWrap(True)
        self._apply_account_hint_style()

        self.viewLayout.setSpacing(12)
        self.viewLayout.addWidget(self.titleRow)
        self.viewLayout.addWidget(self.accountHintLabel)
        self.storeButton: QPushButton | None = None
        self.cardCodeEdit = LineEdit(self.widget)
        self.cardCodeEdit.setPlaceholderText("请输入或粘贴 16 位额度卡密")
        self.cardCodeEdit.setClearButtonEnabled(True)
        self.cardCodeEdit.setMaxLength(16)
        self.cardCodeEdit.setFixedHeight(36)
        if redeem_only:
            self.viewLayout.addWidget(self.cardCodeEdit)
        else:
            self._add_purchase_form()

        self.loadingLabel = BodyLabel("", self.widget)
        self.loadingLabel.hide()
        self.viewLayout.addWidget(self.loadingLabel)

        self.yesButton.setText("立即兑换")
        self.yesButton.installEventFilter(self)
        self.yesButtonSpinner = make_spinner(self.yesButton)
        self.cancelButton.setText("取消")
        self._layout_yes_button_spinner()
        self._refresh_account_hint()

    def _add_purchase_form(self) -> None:
        self.shopCard = PushSettingCard(
            "前往购买", FluentIcon.SHOPPING_CART, SHOP_TITLE, SHOP_HINT, self.widget
        )
        self.storeButton = self.shopCard.button
        configure_shop_button(self.storeButton)
        self.viewLayout.addWidget(self.shopCard)
        self.formCard, form_layout = make_card_layout(
            self.widget, margins=(18, 14, 18, 16), spacing=8
        )
        self.cardCodeTitleLabel = StrongBodyLabel("卡密兑换", self.formCard)
        _, redeem_header = make_icon_row(self.formCard, FluentIcon.TAG, self.cardCodeTitleLabel)
        form_layout.addLayout(redeem_header)
        form_layout.addWidget(self.cardCodeEdit)
        self.viewLayout.addWidget(self.formCard)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.cardCodeEdit.setFocus()
        self._apply_account_hint_style()
        self._refresh_account_hint()
        self._layout_yes_button_spinner()

    def eventFilter(self, obj, e) -> bool:
        if obj is getattr(self, "yesButton", None) and e.type() in {
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.FontChange,
        }:
            self._layout_yes_button_spinner()
        return super().eventFilter(obj, e)

    def validate(self) -> bool:
        self._refresh_account_hint()
        if self._redeeming:
            self._show_pending_warning()
            return False
        card_code = str(self.cardCodeEdit.text() or "").strip()
        if not card_code:
            _show_dialog_bar(self, "warning", "请输入卡密", 2000)
            return False
        if re.fullmatch(r"[a-z0-9]{16}", card_code) is None:
            _show_dialog_bar(self, "warning", "卡密格式应为16位小写字母或数字", 2200)
            return False

        confirm_box = MessageBox("确认兑换", "兑换后无法撤回，确认继续？", self)
        confirm_box.yesButton.setText("确认兑换")
        confirm_box.cancelButton.setText("取消")
        if not confirm_box.exec():
            return False

        self._set_redeeming(True)
        try:
            future = self._submit_async_task(
                "quota_card_redemption", lambda: redeem_card_async(card_code)
            )
        except Exception as exc:
            self._redeemFinished.emit(False, exc)
            return False

        def _on_redeem_done(done: Future[_RedeemResult]) -> None:
            try:
                self._redeemFinished.emit(True, done.result())
            except Exception as exc:
                self._redeemFinished.emit(False, exc)

        future.add_done_callback(_on_redeem_done)
        return False

    def reject(self) -> None:
        if self._redeeming:
            self._show_pending_warning()
            return
        super().reject()

    def _refresh_account_hint(self) -> None:
        self._apply_account_hint_style()
        snapshot = get_session_snapshot()
        if has_authenticated_session():
            self.accountHintLabel.setText(f"用户 ID：{int(snapshot.get('user_id') or 0)}")
            return
        self.accountHintLabel.setText(
            "将优先恢复本机账户；账户记录失效时凭卡密重新开通"
            if snapshot.get("has_valid_user_id")
            else "首次兑换将自动开通随机 IP 账户并保存登录凭据"
        )

    def _apply_account_hint_style(self) -> None:
        apply_font(self.accountHintLabel, px=12)
        apply_muted_text_color(self.accountHintLabel)

    def _set_redeeming(self, redeeming: bool) -> None:
        self._redeeming = bool(redeeming)
        for widget in (self.cardCodeEdit, self.storeButton, self.cancelButton, self.yesButton):
            if widget is not None:
                widget.setEnabled(not redeeming)
        self.yesButton.setText("兑换中..." if redeeming else "立即兑换")
        self._layout_yes_button_spinner()
        QFluentCompat.set_indeterminate_progress_active(self.yesButtonSpinner, redeeming)
        self.loadingLabel.setText("正在兑换，请稍等..." if redeeming else "")
        self.loadingLabel.setVisible(bool(redeeming))

    def _layout_yes_button_spinner(self) -> None:
        text_w = self.yesButton.fontMetrics().horizontalAdvance(self.yesButton.text() or "")
        left = max(10, (self.yesButton.width() - text_w) // 2)
        self.yesButtonSpinner.move(
            max(10, left - self.yesButtonSpinner.width() - 6),
            max(0, (self.yesButton.height() - self.yesButtonSpinner.height()) // 2),
        )

    def _show_pending_warning(self) -> None:
        _show_dialog_bar(self, "warning", "额度兑换还未完成，请稍等...", 2200)

    @Slot(bool, object)
    def _on_redeem_finished(self, success: bool, payload: object) -> None:
        self._set_redeeming(False)
        self._refresh_account_hint()
        if success:
            data = payload if isinstance(payload, dict) else {}
            quota = format_quota_value(float(data.get("card_quota") or 0.0))
            msg = (
                f"兑换成功，已到账 {quota}！"
                if data.get("redeemed", True)
                else "已恢复上次兑换的账户，额度未重复增加"
            )
            InfoBar.success("", msg, parent=self, position=InfoBarPosition.TOP, duration=3200)
            self.cardCodeEdit.clear()
            QTimer.singleShot(1400, self.accept)
            return

        exc = (
            payload
            if isinstance(payload, BaseException)
            else RuntimeError(str(payload or "兑换失败"))
        )
        if isinstance(exc, RandomIPAuthError):
            msg = _REDEEM_ERROR_MESSAGES.get(
                str(exc.detail or "").strip(), format_random_ip_error(exc)
            )
        else:
            logging.warning("额度兑换失败", exc_info=exc)
            msg = f"兑换失败：{exc}"
        InfoBar.error("", msg, parent=self, position=InfoBarPosition.TOP, duration=3200)


def load_shop_icon() -> QIcon | None:
    icon_path = get_resource_path(QuotaRedeemDialog._SHOP_ICON_PATH)
    return QIcon(icon_path) if os.path.exists(icon_path) else None
