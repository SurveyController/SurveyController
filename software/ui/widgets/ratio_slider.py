from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import BodyLabel
from qfluentwidgets import Slider as QfSlider

from software.ui.helpers.layout_helpers import make_hbox, make_vbox


class RatioSlider(QWidget):
    valueChanged = Signal(dict)

    def __init__(self, labels: dict, parent=None):
        super().__init__(parent)
        if len(labels) != 3:
            raise ValueError("RatioSlider 必须包含恰好3个滑块")
        self.keys = list(labels.keys())
        self.labels = labels
        self._updating = False
        layout = make_vbox(self, spacing=12)
        self.sliders: dict[str, QfSlider] = {}
        self.value_labels: dict[str, BodyLabel] = {}

        for key in self.keys:
            row = make_hbox(spacing=12)
            label = BodyLabel(labels[key], self)
            label.setFixedWidth(100)
            row.addWidget(label)

            slider = QfSlider(Qt.Orientation.Horizontal, self)
            slider.setRange(0, 100)
            slider.setValue(33)
            slider.setMinimumWidth(140)
            slider.valueChanged.connect(lambda v, k=key: self._on_slider_changed(k, v))
            self.sliders[key] = slider
            row.addWidget(slider, 1)

            value_label = BodyLabel("33%", self)
            value_label.setFixedWidth(50)
            value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.value_labels[key] = value_label
            row.addWidget(value_label)
            layout.addLayout(row)

        self._set_values_silently({key: 33 for key in self.keys})
        self._normalize_values()

    def _on_slider_changed(self, changed_key: str, new_value: int):
        if self._updating:
            return
        values = self.getValues()
        values[changed_key] = new_value
        other_keys = [k for k in self.keys if k != changed_key]
        remaining = max(0, 100 - new_value)
        other_sum = sum(values[k] for k in other_keys)
        if other_sum > 0:
            for k in other_keys:
                values[k] = int(remaining * (values[k] / other_sum))
        else:
            values[other_keys[0]] = remaining // 2
            values[other_keys[1]] = remaining - values[other_keys[0]]
        if (diff := 100 - sum(values.values())) != 0:
            values[other_keys[0]] += diff
        self._set_values_silently(values)
        self.valueChanged.emit(values)

    def _set_values_silently(self, values: dict):
        self._updating = True
        for key, value in values.items():
            if key in self.sliders:
                self.sliders[key].setValue(value)
                self.value_labels[key].setText(f"{value}%")
        self._updating = False

    def _normalize_values(self):
        values = self.getValues()
        total = sum(values.values())
        if total == 100:
            return
        if total > 0:
            values = {k: int(v * 100 / total) for k, v in values.items()}
        else:
            values = {k: (33 if i < 2 else 34) for i, k in enumerate(self.keys)}
        if (diff := 100 - sum(values.values())) != 0:
            values[self.keys[0]] += diff
        self._set_values_silently(values)

    def getValues(self) -> dict:
        return {key: self.sliders[key].value() for key in self.keys}

    def setValues(self, values: dict):
        total = sum(values.values())
        if total != 100:
            raise ValueError(f"滑块值总和必须为100%，当前为{total}%")
        self._set_values_silently(values)
        self.valueChanged.emit(values)

    def setEnabled(self, arg__1: bool):
        super().setEnabled(arg__1)
        for slider in self.sliders.values():
            slider.setEnabled(arg__1)
