from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    ExpandGroupSettingCard,
    IndicatorPosition,
    SettingCard,
    StrongBodyLabel,
    SwitchButton,
    setCustomStyleSheet,
)

from software.ui.helpers.layout_helpers import make_hbox, make_vbox
from software.ui.widgets.value_slider import ValueSlider


def set_widget_enabled_with_opacity(
    widget: QWidget, enabled: bool, *, disabled_opacity: float = 0.4
) -> None:
    widget.setEnabled(bool(enabled))
    effect = widget.graphicsEffect()
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setOpacity(1.0 if enabled else float(disabled_opacity))


def _make_zh_switch(parent: QWidget) -> SwitchButton:
    button = SwitchButton(parent, IndicatorPosition.RIGHT)
    button.setOnText("开")
    button.setOffText("关")
    return button


class SliderSettingCard(SettingCard):
    def __init__(
        self, icon, title, content, min_val=1, max_val=99999, default=10, suffix="", parent=None
    ):
        super().__init__(icon, title, content, parent)
        self.slider = ValueSlider(min_val, max_val, default, suffix=suffix, parent=self)
        self.slider.setMinimumWidth(220)
        self.hBoxLayout.addWidget(self.slider, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)

    def value(self):
        return self.slider.value()

    def setValue(self, value):
        self.slider.setValue(value)

    def setRange(self, min_val: int, max_val: int) -> None:
        self.slider.setRange(min_val, max_val)


class SwitchSettingCard(SettingCard):
    def __init__(self, icon, title, content, parent=None):
        super().__init__(icon, title, content, parent)
        self.switchButton = _make_zh_switch(self)
        self.hBoxLayout.addWidget(self.switchButton, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)

    def isChecked(self):
        return self.switchButton.isChecked()

    def setChecked(self, checked):
        self.switchButton.setChecked(checked)

    def blockSignals(self, b):
        return self.switchButton.blockSignals(b)


class ShortcutSettingCard(ExpandGroupSettingCard):
    def __init__(self, icon, title, content, steps, parent=None):
        super().__init__(icon, title, content, parent)
        self.switchButton = _make_zh_switch(self)
        self.addWidget(self.switchButton)
        for step, bindings in steps:
            group = QWidget(self)
            rows = make_vbox(group, margins=(48, 10, 24, 10), spacing=6)
            for index, (keys, action) in enumerate(bindings):
                row = make_hbox(spacing=16)
                label = StrongBodyLabel(step if index == 0 else "", group)
                label.setFixedWidth(90)
                row.addWidget(label)
                row.addWidget(BodyLabel(action, group), 1)
                key = BodyLabel(keys, group)
                key.setAlignment(Qt.AlignmentFlag.AlignCenter)
                key.setMinimumWidth(62)
                style = (
                    "BodyLabel {background:rgba(128,128,128,0.12);"
                    "border:1px solid rgba(128,128,128,0.35);border-radius:5px;padding:3px 9px;}"
                )
                setCustomStyleSheet(key, style, style)
                row.addWidget(key)
                rows.addLayout(row)
            self.addGroupWidget(group)
        self.switchButton.checkedChanged.connect(self._sync_expand)
        self._sync_expand(False)

    def _sync_expand(self, enabled: bool) -> None:
        self.card.expandButton.setEnabled(enabled)
        self.setExpand(enabled)

    def isChecked(self) -> bool:
        return self.switchButton.isChecked()

    def setChecked(self, checked: bool) -> None:
        self.switchButton.setChecked(checked)
        self._sync_expand(checked)


class ExpandComboSwitchSettingCard(ExpandGroupSettingCard):
    def __init__(
        self,
        icon,
        title,
        content,
        combo_label: str,
        *,
        combo_min_width: int = 140,
        combo_suffix: str = "",
        parent=None,
    ):
        super().__init__(icon, title, content, parent)
        self.switchButton = _make_zh_switch(self)
        self.addWidget(self.switchButton)

        self._groupContainer = QWidget(self)
        layout = make_vbox(self._groupContainer, margins=(48, 12, 48, 12), spacing=12)
        row = make_hbox(spacing=8)
        row.addWidget(BodyLabel(combo_label, self._groupContainer))
        row.addStretch(1)

        self.comboBox = ComboBox(self._groupContainer)
        self.comboBox.setMinimumWidth(max(120, int(combo_min_width or 140)))
        row.addWidget(self.comboBox)

        self.suffixLabel = BodyLabel(str(combo_suffix or ""), self._groupContainer)
        self.suffixLabel.setVisible(bool(combo_suffix))
        row.addWidget(self.suffixLabel)
        layout.addLayout(row)

        self.addGroupWidget(self._groupContainer)
        self.setExpand(True)
        self.switchButton.checkedChanged.connect(self._sync_group_enabled)
        self._sync_group_enabled(False)

    def isChecked(self) -> bool:
        return self.switchButton.isChecked()

    def setChecked(self, checked: bool) -> None:
        self.switchButton.setChecked(bool(checked))

    def setContentEnabled(self, enabled: bool) -> None:
        self._sync_group_enabled(bool(enabled))

    def _sync_group_enabled(self, enabled: bool) -> None:
        set_widget_enabled_with_opacity(self._groupContainer, bool(enabled))
