from __future__ import annotations

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ExpandGroupSettingCard,
    FluentIcon,
    IndicatorPosition,
    LineEdit,
    SwitchButton,
)
from surveycore.core.psychometrics.psychometric import (
    DEFAULT_TARGET_ALPHA,
    MAX_TARGET_ALPHA,
    MIN_TARGET_ALPHA,
    normalize_target_alpha,
)

from software.ui.helpers.theme_style import apply_font, apply_muted_text_color
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity


class RandomUASettingCard(ExpandGroupSettingCard):
    def __init__(self, parent=None):
        super().__init__(
            FluentIcon.ROBOT,
            "随机 UA",
            "模拟不同的 User-Agent，例如微信环境或浏览器直链环境",
            parent,
        )

        self.switchButton = SwitchButton(self, IndicatorPosition.RIGHT)
        self.switchButton.setOnText("开")
        self.switchButton.setOffText("关")
        self.addWidget(self.switchButton)

        self._groupContainer = QWidget()
        layout = QVBoxLayout(self._groupContainer)
        layout.setContentsMargins(48, 12, 48, 12)
        layout.setSpacing(16)

        hint_label = BodyLabel(
            "配置不同设备类型的访问占比",
            self._groupContainer,
        )
        apply_font(hint_label, px=12)
        apply_muted_text_color(hint_label)
        layout.addWidget(hint_label)

        from software.ui.widgets.ratio_slider import RatioSlider

        self.ratioSlider = RatioSlider(
            labels={
                "wechat": "微信访问占比",
                "mobile": "手机访问占比",
                "pc": "链接访问占比",
            },
            parent=self._groupContainer,
        )
        layout.addWidget(self.ratioSlider)

        self.addGroupWidget(self._groupContainer)
        self.setExpand(True)
        self.switchButton.checkedChanged.connect(self.setUAEnabled)
        self.setUAEnabled(False)

    def isChecked(self):
        return self.switchButton.isChecked()

    def setChecked(self, checked):
        self.switchButton.setChecked(checked)

    def setUAEnabled(self, enabled):
        set_widget_enabled_with_opacity(self._groupContainer, bool(enabled))

    def getRatios(self) -> dict:
        return self.ratioSlider.getValues()

    def setRatios(self, ratios: dict):
        self.ratioSlider.setValues(ratios)


class ReliabilitySettingCard(ExpandGroupSettingCard):
    def __init__(self, parent=None):
        super().__init__(
            FluentIcon.CERTIFICATE,
            "提升问卷信度",
            "仅对量表/评分/矩阵量表/量表型单选生效，不确保信度完全符合预期，请勿用于正式环境。",
            parent,
        )

        self.switchButton = SwitchButton(self, IndicatorPosition.RIGHT)
        self.switchButton.setOnText("开")
        self.switchButton.setOffText("关")
        self.addWidget(self.switchButton)

        self._groupContainer = QWidget(self)
        layout = QVBoxLayout(self._groupContainer)
        layout.setContentsMargins(48, 12, 48, 12)
        layout.setSpacing(12)

        alpha_row = QHBoxLayout()
        alpha_row.setContentsMargins(0, 0, 0, 0)
        alpha_row.setSpacing(8)

        alpha_label = BodyLabel("目标 Cronbach's α 系数", self._groupContainer)
        self.alphaEdit = LineEdit(self._groupContainer)
        placeholder = (
            f"{MIN_TARGET_ALPHA:.2f} - {MAX_TARGET_ALPHA:.2f}（默认 {DEFAULT_TARGET_ALPHA:g}）"
        )
        self.alphaEdit.setPlaceholderText(placeholder)
        self.alphaEdit.setFixedWidth(120)
        self.alphaEdit.setFixedHeight(36)
        self.alphaEdit.setText(f"{DEFAULT_TARGET_ALPHA:g}")

        validator = QDoubleValidator(MIN_TARGET_ALPHA, MAX_TARGET_ALPHA, 2, self.alphaEdit)
        validator.setNotation(QDoubleValidator.Notation.StandardNotation)
        self.alphaEdit.setValidator(validator)

        alpha_row.addWidget(alpha_label)
        alpha_row.addStretch(1)
        alpha_row.addWidget(self.alphaEdit)

        layout.addLayout(alpha_row)

        self.addGroupWidget(self._groupContainer)
        self.setExpand(True)
        self.switchButton.checkedChanged.connect(self._sync_enabled)
        self._sync_enabled(False)

    def _sync_enabled(self, enabled: bool) -> None:
        set_widget_enabled_with_opacity(self._groupContainer, bool(enabled))

    def isChecked(self) -> bool:
        return self.switchButton.isChecked()

    def setChecked(self, checked: bool) -> None:
        self.switchButton.setChecked(bool(checked))

    def get_alpha(self) -> float:
        return normalize_target_alpha((self.alphaEdit.text() or "").strip())

    def set_alpha(self, value: float) -> None:
        num = normalize_target_alpha(value)
        text = f"{num:.2f}".rstrip("0").rstrip(".")
        if not text:
            text = f"{DEFAULT_TARGET_ALPHA:g}"
        if self.alphaEdit.text() != text:
            self.alphaEdit.setText(text)
