from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, HorizontalSeparator, LineEdit
from surveycore.core.questions.config import QuestionEntry

from software.ui.helpers.theme_style import apply_font
from software.ui.widgets.no_wheel import NoWheelSlider

from .constants import ANSWER_WEIGHT_MIN, MULTIPLE_OPTION_WEIGHT_MAX
from .utils import _apply_label_color, _bind_slider_input, _shorten_text


def build_attached_select_section(
    wizard: Any,
    idx: int,
    entry: QuestionEntry,
    card: CardWidget,
    card_layout: QVBoxLayout,
) -> None:
    raw_configs = getattr(entry, "attached_option_selects", None) or []
    if not isinstance(raw_configs, list) or not raw_configs:
        return

    stored_configs: List[Dict[str, Any]] = []
    separator = HorizontalSeparator(card)
    separator.setContentsMargins(0, 4, 0, 4)
    card_layout.addWidget(separator)

    section_title = BodyLabel("嵌入式下拉", card)
    apply_font(section_title, px=12, weight=QFont.Weight.DemiBold)
    _apply_label_color(section_title, "#444444", "#e0e0e0")
    card_layout.addWidget(section_title)

    for item in raw_configs:
        if not isinstance(item, dict):
            continue
        select_options_raw = item.get("select_options")
        if not isinstance(select_options_raw, list):
            continue
        select_options = [
            str(opt or "").strip() for opt in select_options_raw if str(opt or "").strip()
        ]
        if not select_options:
            continue
        try:
            raw_option_index = item.get("option_index")
            if raw_option_index is None:
                raise ValueError("option_index is missing")
            option_index = int(raw_option_index)
        except Exception:
            option_index = len(stored_configs)
        option_text = str(item.get("option_text") or "").strip() or f"第{option_index + 1}项"

        raw_weights = item.get("weights")
        weights: List[float] = []
        if isinstance(raw_weights, list) and raw_weights:
            for opt_idx in range(len(select_options)):
                raw_weight = raw_weights[opt_idx] if opt_idx < len(raw_weights) else 0.0
                try:
                    weights.append(max(0.0, float(raw_weight)))
                except Exception:
                    weights.append(0.0)
        if len(weights) < len(select_options):
            weights.extend([1.0] * (len(select_options) - len(weights)))
        if not any(weight > 0 for weight in weights):
            weights = [1.0] * len(select_options)

        item_title = BodyLabel(f"命中“{_shorten_text(option_text, 40)}”", card)
        item_title.setWordWrap(True)
        apply_font(item_title, px=12)
        item_title.setContentsMargins(0, 4, 0, 0)
        _apply_label_color(item_title, "#0f6cbd", "#63b3ff")
        card_layout.addWidget(item_title)

        sliders: List[NoWheelSlider] = []
        for opt_idx, select_text in enumerate(select_options):
            row_widget = QWidget(card)
            row_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            row_layout = QVBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 2)
            row_layout.setSpacing(2)
            row_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

            header_row = QHBoxLayout()
            header_row.setContentsMargins(0, 0, 0, 0)
            header_row.setSpacing(8)

            num_label = BodyLabel(f"{opt_idx + 1}.", card)
            num_label.setFixedWidth(24)
            apply_font(num_label, px=12)
            _apply_label_color(num_label, "#888888", "#a6a6a6")
            header_row.addWidget(num_label)

            text_label = BodyLabel(select_text, card)
            text_label.setWordWrap(True)
            text_label.setMinimumWidth(96)
            text_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            text_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            apply_font(text_label, px=13)
            header_row.addWidget(text_label, 1)

            slider = NoWheelSlider(Qt.Orientation.Horizontal, card)
            slider.setRange(ANSWER_WEIGHT_MIN, MULTIPLE_OPTION_WEIGHT_MAX)
            slider.setValue(
                int(
                    min(
                        MULTIPLE_OPTION_WEIGHT_MAX,
                        max(ANSWER_WEIGHT_MIN, round(weights[opt_idx])),
                    )
                )
            )
            header_row.addStretch(1)

            control_row = QHBoxLayout()
            control_row.setContentsMargins(18, 0, 0, 0)
            control_row.setSpacing(8)

            value_input = LineEdit(card)
            value_input.setFixedWidth(52)
            value_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value_input.setText(str(slider.value()))
            _bind_slider_input(slider, value_input)

            slider.setMinimumWidth(48)
            slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row_layout.addLayout(header_row)
            control_row.addWidget(slider, 1)
            control_row.addWidget(value_input)
            row_layout.addLayout(control_row)

            card_layout.addWidget(row_widget)
            sliders.append(slider)

        ratio_preview_label = BodyLabel("", card)
        ratio_preview_label.setWordWrap(True)
        ratio_preview_label.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Maximum,
        )
        apply_font(ratio_preview_label, px=12)
        _apply_label_color(ratio_preview_label, "#666666", "#bfbfbf")
        card_layout.addWidget(ratio_preview_label)

        def _update_option_preview(
            _value: int = 0,
            _label=ratio_preview_label,
            _sliders=sliders,
            _options=select_options,
        ):
            wizard._refresh_ratio_preview_label(
                _label,
                _sliders,
                _options,
                "下拉占比：",
            )

        for slider in sliders:
            slider.valueChanged.connect(_update_option_preview)
        _update_option_preview()

        stored_configs.append(
            {
                "option_index": option_index,
                "option_text": option_text,
                "select_options": select_options,
                "sliders": sliders,
            }
        )

    if stored_configs:
        wizard.attached_select_slider_map[idx] = stored_configs
