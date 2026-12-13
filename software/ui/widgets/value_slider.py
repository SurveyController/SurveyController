from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget
from qfluentwidgets import BodyLabel, Slider

from software.ui.helpers.layout_helpers import make_hbox


class ValueSlider(QWidget):
    valueChanged = Signal(int)

    def __init__(self, min_val: int, max_val: int, default: int = 1, suffix: str = "", parent=None):
        super().__init__(parent)
        self._suffix = str(suffix or "")
        layout = make_hbox(self, spacing=10)
        self.slider = Slider(Qt.Orientation.Horizontal, self)
        self.valueLabel = BodyLabel(self)
        self.valueLabel.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.valueLabel, 0)
        self.slider.valueChanged.connect(self._on_value_changed)
        self.setRange(min_val, max_val)
        self.setValue(default)

    def _label_text(self, value: int) -> str:
        return f"{int(value)}{self._suffix}"

    def _refresh_label_width(self) -> None:
        sample = max(
            (self._label_text(self.slider.minimum()), self._label_text(self.slider.maximum())),
            key=len,
        )
        self.valueLabel.setFixedWidth(self.valueLabel.fontMetrics().horizontalAdvance(sample) + 8)

    def _on_value_changed(self, value: int) -> None:
        self.valueLabel.setText(self._label_text(value))
        self.valueChanged.emit(int(value))

    def setRange(self, min_val: int, max_val: int) -> None:
        lo, hi = int(min_val), max(int(min_val), int(max_val))
        self.slider.setRange(lo, hi)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(max(1, (hi - lo) // 8))
        self._refresh_label_width()
        self.setValue(max(lo, min(hi, self.value())))
        self.slider.updateGeometry()

    def setValue(self, value: int) -> None:
        clamped = max(self.slider.minimum(), min(self.slider.maximum(), int(value)))
        self.slider.setValue(clamped)
        self.valueLabel.setText(self._label_text(self.slider.value()))
        self.slider.updateGeometry()

    def value(self) -> int:
        return int(self.slider.value())

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(bool(enabled))
        effect = self.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effect)
        effect.setOpacity(1.0 if enabled else 0.4)
