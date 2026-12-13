from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, InfoBadge, LineEdit, PushButton
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.helpers.theme_style import apply_font
from software.ui.widgets.no_wheel import NoWheelSlider

from .constants import ANSWER_WEIGHT_MAX, ANSWER_WEIGHT_MIN
from .psycho_config import PSYCHO_SUPPORTED_TYPES
from .utils import _apply_label_color, _shorten_text
from .wizard_sections_common import (
    _TEXT_RANDOM_ID_CARD,
    _TEXT_RANDOM_ID_CARD_TOKEN,
    _TEXT_RANDOM_INTEGER,
    _TEXT_RANDOM_MOBILE,
    _TEXT_RANDOM_MOBILE_TOKEN,
    _TEXT_RANDOM_NAME,
    _TEXT_RANDOM_NAME_TOKEN,
    _TEXT_RANDOM_NONE,
    WizardSectionsCommonMixin,
)
from .wizard_sections_location import WizardSectionsLocationMixin
from .wizard_sections_slider import WizardSectionsSliderMixin
from .wizard_sections_text import WizardSectionsTextMixin


class WizardSectionsMixin(
    WizardSectionsCommonMixin,
    WizardSectionsLocationMixin,
    WizardSectionsTextMixin,
    WizardSectionsSliderMixin,
):
    text_container_map: dict[int, QWidget]
    text_add_btn_map: dict[int, PushButton]
    location_combo_map: dict[int, Any]
    text_random_int_min_edit_map: dict[int, LineEdit]
    text_random_int_max_edit_map: dict[int, LineEdit]
    ai_check_map: dict[int, Any]
    text_random_mode_map: dict[int, str]
    text_edit_map: dict[int, Any]
    info: list[SurveyQuestionMeta]
    reliability_mode_enabled: bool
    matrix_row_slider_map: dict[int, list[list[NoWheelSlider]]]
    entries: list[QuestionEntry]
    slider_map: dict[int, list[NoWheelSlider]]
    bias_preset_map: dict[int, Any]
    option_fill_edit_map: dict[int, dict[int, list[LineEdit]]]
    option_fill_state_map: dict[int, Any]

    def _get_entry_info(self, idx: int) -> SurveyQuestionMeta:
        raise NotImplementedError

    def _media_items_for(
        self, idx: int, scope: str, index: int | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _resolve_matrix_weights(
        self, entry: QuestionEntry, rows: int, columns: int
    ) -> list[list[float]]:
        raise NotImplementedError

    def _resolve_slider_bounds(self, idx: int, entry: Any) -> tuple[int, int]:
        raise NotImplementedError

    def _build_matrix_section(
        self,
        idx: int,
        entry: QuestionEntry,
        card: CardWidget,
        card_layout: QVBoxLayout,
        option_texts: list[str],
        row_texts: list[str],
    ) -> None:
        info_rows = self._get_entry_info(idx).get("rows", 0)
        try:
            info_rows = int(info_rows or 0)
        except Exception:
            info_rows = 0
        rows = max(1, int(entry.rows or 1), info_rows)
        columns = max(1, int(entry.option_count or len(option_texts) or 1))
        if len(row_texts) < rows:
            row_texts += [""] * (rows - len(row_texts))

        is_psycho = entry.question_type in PSYCHO_SUPPORTED_TYPES
        saved_bias = getattr(entry, "psycho_bias", None)
        matrix_row_preset_segs = []

        per_row_view = QWidget(card)
        per_row_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        per_row_layout = QVBoxLayout(per_row_view)
        per_row_layout.setContentsMargins(0, 0, 0, 0)
        per_row_layout.setSpacing(4)
        per_row_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        card_layout.addWidget(per_row_view)

        matrix_weights = self._resolve_matrix_weights(entry, rows, columns)
        per_row_sliders: list[list[NoWheelSlider]] = []
        per_row_values = (
            matrix_weights if matrix_weights else [[1.0] * columns for _ in range(rows)]
        )
        for row_idx in range(rows):
            row_card = CardWidget(per_row_view)
            row_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            row_card_layout = QVBoxLayout(row_card)
            row_card_layout.setContentsMargins(10, 6, 10, 4)
            row_card_layout.setSpacing(3)
            row_card_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
            row_label_text = row_texts[row_idx] if row_idx < len(row_texts) else ""
            row_label = BodyLabel(
                _shorten_text(f"第{row_idx + 1}行：{row_label_text}", 60)
                if row_label_text
                else f"第{row_idx + 1}行",
                row_card,
            )
            apply_font(row_label, weight=QFont.Weight.Medium)
            _apply_label_color(row_label, "#444444", "#e0e0e0")
            row_card_layout.addWidget(row_label)

            if is_psycho:
                if isinstance(saved_bias, list) and row_idx < len(saved_bias):
                    current_bias = saved_bias[row_idx] or "custom"
                else:
                    current_bias = (saved_bias if isinstance(saved_bias, str) else None) or "custom"
                matrix_row_preset_segs.append(
                    self._build_bias_preset_row(row_card, row_card_layout, current_bias)
                )

            row_sliders: list[NoWheelSlider] = []
            values = per_row_values[row_idx]
            for col_idx in range(columns):
                opt_text = (
                    option_texts[col_idx] if col_idx < len(option_texts) else f"列 {col_idx + 1}"
                )
                option_widget = self._build_media_text_widget(
                    row_card,
                    idx=idx,
                    scope="option",
                    media_index=col_idx,
                    text=opt_text,
                    text_width=0,
                    font_style="font-size: 13px;",
                )
                try:
                    init_val = int(values[col_idx])
                except Exception:
                    init_val = 1
                opt_widget, slider = self._build_weight_slider_row(
                    row_card,
                    header_widgets=[(option_widget, 1)],
                    slider_min=ANSWER_WEIGHT_MIN,
                    slider_max=ANSWER_WEIGHT_MAX,
                    slider_value=init_val,
                )
                row_card_layout.addWidget(opt_widget)
                row_sliders.append(slider)

            per_row_sliders.append(row_sliders)
            self._add_ratio_preview_label(
                row_card,
                row_card_layout,
                row_sliders,
                option_texts,
                "本行目标占比（实际会小幅波动）：",
            )
            per_row_layout.addWidget(row_card)

        self.matrix_row_slider_map[idx] = per_row_sliders
        if matrix_row_preset_segs:
            self.bias_preset_map[idx] = matrix_row_preset_segs
            for seg, row_sliders in zip(matrix_row_preset_segs, per_row_sliders, strict=False):
                self._wire_bias_preset_sliders(seg, row_sliders)

    def _build_order_section(
        self,
        idx: int,
        card: CardWidget,
        card_layout: QVBoxLayout,
        option_texts: list[str],
    ) -> None:
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 2, 0, 2)
        status_row.setSpacing(8)
        order_badge = InfoBadge.custom(
            "强制随机排列",
            QColor("#9a6700"),
            QColor("#f2c94c"),
            parent=card,
        )
        order_hint = BodyLabel("不支持手动配置", card)
        apply_font(order_hint, px=12)
        _apply_label_color(order_hint, "#666666", "#a6a6a6")
        status_row.addWidget(order_badge)
        status_row.addWidget(order_hint)
        status_row.addStretch(1)
        card_layout.addLayout(status_row)

        if option_texts:
            list_container = QWidget(card)
            list_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
            list_container.setAutoFillBackground(False)
            list_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            list_layout = QVBoxLayout(list_container)
            list_layout.setContentsMargins(0, 4, 0, 0)
            list_layout.setSpacing(4)
            for opt_idx, opt_text in enumerate(option_texts, 1):
                row_label = BodyLabel(
                    f"{opt_idx}. {str(opt_text or '').strip() or f'选项{opt_idx}'}",
                    list_container,
                )
                row_label.setWordWrap(True)
                row_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                row_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
                apply_font(row_label, px=12)
                _apply_label_color(row_label, "#666666", "#a6a6a6")
                list_layout.addWidget(row_label)
            card_layout.addWidget(list_container)


__all__ = [
    "_TEXT_RANDOM_ID_CARD",
    "_TEXT_RANDOM_ID_CARD_TOKEN",
    "_TEXT_RANDOM_INTEGER",
    "_TEXT_RANDOM_MOBILE",
    "_TEXT_RANDOM_MOBILE_TOKEN",
    "_TEXT_RANDOM_NAME",
    "_TEXT_RANDOM_NAME_TOKEN",
    "_TEXT_RANDOM_NONE",
    "WizardSectionsMixin",
]
