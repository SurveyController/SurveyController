from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    IconWidget,
    InfoBadge,
    PillPushButton,
)

from software.ui.helpers.theme_style import apply_transparent_surface

STEP_BAR_HEIGHT = 52

WIZARD_STEPS: tuple[tuple[str, str], ...] = (
    ("import", "1 导入问卷"),
    ("questions", "2 题目配置"),
    ("strategy", "3 逻辑规则"),
    ("run_setup", "4 运行设置"),
    ("execution", "5 执行看板"),
)


class WizardStepBar(QWidget):
    stepRequested = Signal(str)

    def __init__(
        self,
        steps: Sequence[tuple[str, str]] = WIZARD_STEPS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._steps: list[tuple[str, str]] = list(steps)
        self._buttons: dict[str, PillPushButton] = {}
        self._current_step: str = self._steps[0][0] if self._steps else ""
        self._unlocked_steps: set[str] = {self._current_step} if self._current_step else set()
        self._locked_all: bool = False
        apply_transparent_surface(self)
        self.setFixedHeight(STEP_BAR_HEIGHT)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 8, 20, 8)
        layout.setSpacing(8)

        for idx, (step_key, label) in enumerate(self._steps):
            if idx > 0:
                chevron = IconWidget(FluentIcon.CHEVRON_RIGHT, self)
                chevron.setFixedSize(QSize(12, 12))
                layout.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)

            btn = PillPushButton(label, self)
            btn.setFixedHeight(32)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, key=step_key: self._on_step_clicked(key))
            self._buttons[step_key] = btn
            layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addStretch(1)

        self.weixin_only_badge = InfoBadge.custom(
            "仅微信可作答", QColor("#166534"), QColor("#4ade80"), parent=self
        )
        self.weixin_only_badge.hide()
        layout.addWidget(self.weixin_only_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.context_label = CaptionLabel("", self)
        self.context_label.setSizePolicy(
            QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Preferred,
        )
        self.context_label.setMaximumWidth(280)
        self.context_label.hide()
        layout.addWidget(self.context_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self._sync_button_states()

    def _on_step_clicked(self, step_key: str) -> None:
        if self._locked_all and step_key != self._current_step:
            self._sync_button_states()
            return
        if step_key not in self._unlocked_steps:
            self._sync_button_states()
            return
        self._sync_button_states()
        if step_key != self._current_step:
            self.stepRequested.emit(step_key)

    def set_current_step(self, step_key: str) -> None:
        if step_key not in self._buttons:
            return
        self._current_step = step_key
        self._unlocked_steps.add(step_key)
        self._sync_button_states()

    def current_step(self) -> str:
        return self._current_step

    def set_unlocked_steps(self, step_keys: Sequence[str]) -> None:
        valid = {key for key in step_keys if key in self._buttons}
        if self._current_step:
            valid.add(self._current_step)
        self._unlocked_steps = valid
        self._sync_button_states()

    def set_navigation_locked(self, locked: bool) -> None:
        self._locked_all = bool(locked)
        self._sync_button_states()

    def set_context_text(self, text: str, *, weixin_only: bool = False) -> None:
        clean = str(text or "").strip()
        self.weixin_only_badge.setVisible(
            bool(clean) and weixin_only and self._current_step == "questions"
        )
        if clean:
            self.context_label.setText(clean)
            self.context_label.setToolTip(clean)
            self.context_label.show()
        else:
            self.context_label.setText("")
            self.context_label.setToolTip("")
            self.context_label.hide()

    def step_button(self, step_key: str) -> PillPushButton | None:
        return self._buttons.get(step_key)

    def _sync_button_states(self) -> None:
        for step_key, btn in self._buttons.items():
            is_current = step_key == self._current_step
            is_enabled = is_current or ((not self._locked_all) and step_key in self._unlocked_steps)
            btn.blockSignals(True)
            btn.setChecked(is_current)
            btn.setEnabled(is_enabled)
            btn.blockSignals(False)
