from __future__ import annotations

from typing import TYPE_CHECKING, cast

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget, InfoBadge, LineEdit
from surveycore.core.questions.config import QuestionEntry

from software.ui.pages.workbench.shared.layout_helpers import vbox
from software.ui.widgets.no_wheel import NoWheelSlider

from .constants import ANSWER_WEIGHT_MAX, ANSWER_WEIGHT_MIN, MULTIPLE_OPTION_WEIGHT_MAX
from .fill_mode_selector import (
    FILL_MODE_AI,
    FILL_MODE_ID_CARD,
    FILL_MODE_MOBILE,
    FILL_MODE_NAME,
)
from .psycho_config import entry_supports_psycho_presets
from .wizard_sections_common import (
    _TEXT_RANDOM_NONE,
    WizardSectionsCommonMixin,
    make_index_label,
    make_transparent_widget,
)

if TYPE_CHECKING:
    from qfluentwidgets import SegmentedWidget

    from .editor_types import OptionFillState

_OPTION_FILL_PLACEHOLDERS = {
    FILL_MODE_AI: "AI 生成",
    FILL_MODE_NAME: "随机姓名",
    FILL_MODE_MOBILE: "随机手机号",
    FILL_MODE_ID_CARD: "随机身份证",
}


class WizardSectionsSliderMixin(WizardSectionsCommonMixin if TYPE_CHECKING else object):
    if TYPE_CHECKING:
        entries: list[QuestionEntry]
        bias_preset_map: dict[int, SegmentedWidget | list[SegmentedWidget]]
        slider_map: dict[int, list[NoWheelSlider]]
        option_fill_edit_map: dict[int, dict[int, list[LineEdit]]]
        option_fill_state_map: dict[int, dict[int, OptionFillState]]

        def _resolve_slider_bounds(self, idx: int, entry: QuestionEntry) -> tuple[int, int]: ...

    def _build_slider_section(
        self,
        idx: int,
        entry: QuestionEntry,
        card: CardWidget,
        card_layout: QVBoxLayout,
        option_texts: list[str],
    ) -> None:
        slider_min, slider_max = (
            self._resolve_slider_bounds(idx, entry) if entry.question_type == "slider" else (0, 100)
        )
        options = max(1, int(entry.option_count or 1))
        preset_seg = None
        if entry_supports_psycho_presets(entry, option_texts):
            preset_seg = self._build_bias_preset_row(
                card, card_layout, getattr(entry, "psycho_bias", "custom") or "custom"
            )
            self.bias_preset_map[idx] = preset_seg

        is_multiple = entry.question_type == "multiple"
        if is_multiple:
            default_weight, range_min_v, range_max_v = (
                50,
                ANSWER_WEIGHT_MIN,
                MULTIPLE_OPTION_WEIGHT_MAX,
            )
        elif entry.question_type == "slider":
            default_weight, range_min_v, range_max_v = (
                round((slider_min + slider_max) / 2),
                slider_min,
                slider_max,
            )
        else:
            default_weight, range_min_v, range_max_v = 1, ANSWER_WEIGHT_MIN, ANSWER_WEIGHT_MAX

        raw_weights: list[float] | list[list[float]] | None = entry.custom_weights
        if not isinstance(raw_weights, (list, tuple)) or not raw_weights:
            raw_weights = (
                entry.probabilities if isinstance(entry.probabilities, (list, tuple)) else []
            )
        weights = cast(list[float], list(raw_weights or []))
        if len(weights) < options:
            weights += [default_weight] * (options - len(weights))

        info_entry = self._get_entry_info(idx)
        fillable_option_set = set(
            self._normalize_fillable_option_indices(info_entry.get("fillable_options"), options)
            or self._normalize_fillable_option_indices(
                getattr(entry, "fillable_option_indices", None), options
            )
        )
        saved_option_fill_texts = list(getattr(entry, "option_fill_texts", []) or [])
        jump_map = {
            rule["option_index"]: rule["jumpto"]
            for rule in (info_entry.get("jump_rules") or [])
            if rule.get("option_index") is not None and rule.get("jumpto") is not None
        }
        has_jump = bool(info_entry.get("has_jump"))

        sliders: list[NoWheelSlider] = []
        option_fill_edits: dict[int, list[LineEdit]] = {}
        option_fill_states: dict[int, OptionFillState] = {}

        for opt_idx in range(options):
            opt_text = option_texts[opt_idx] if opt_idx < len(option_texts) else "选项"
            option_widget = self._build_media_text_widget(
                card,
                idx=idx,
                scope="option",
                media_index=opt_idx,
                text=opt_text,
                text_width=0,
                font_style="font-size: 13px;",
            )
            header_widgets: list[tuple[QWidget, int]] = [
                (make_index_label(opt_idx + 1, card), 0),
                (option_widget, 0),
            ]
            if opt_idx in fillable_option_set:
                header_widgets.append(
                    (
                        InfoBadge.custom(
                            "附带填空", QColor("#038387"), QColor("#4fd1c5"), parent=card
                        ),
                        0,
                    )
                )
            if has_jump and opt_idx in jump_map:
                jumpto = jump_map[opt_idx]
                jump_text = "提前结束" if jumpto > len(self.entries) else f"跳至第{jumpto}题"
                header_widgets.append(
                    (
                        InfoBadge.custom(
                            jump_text, QColor("#d93025"), QColor("#ff6b6b"), parent=card
                        ),
                        0,
                    )
                )

            sliders.append(
                self._add_weight_slider_row(
                    card,
                    card_layout,
                    header_widgets=header_widgets,
                    slider_min=range_min_v,
                    slider_max=range_max_v,
                    slider_value=int(weights[opt_idx]),
                    show_percent=is_multiple,
                )
            )
            if opt_idx not in fillable_option_set:
                continue

            raw_fill_value = (
                saved_option_fill_texts[opt_idx] if opt_idx < len(saved_option_fill_texts) else None
            )
            scalar_fill = raw_fill_value if isinstance(raw_fill_value, str) else None
            fill_mode, fill_ai_enabled = self._resolve_option_fill_mode(scalar_fill)
            range_min, range_max = self._resolve_option_fill_int_range(scalar_fill)
            fill_container = make_transparent_widget(card, expanding_max=False)
            fill_layout = vbox(fill_container, margins=(18, 2, 0, 6), spacing=4)

            if isinstance(raw_fill_value, list) and raw_fill_value:
                initial_fill_texts = [str(item_text or "") for item_text in raw_fill_value]
            elif fill_mode == _TEXT_RANDOM_NONE and not fill_ai_enabled and scalar_fill:
                initial_fill_texts = [scalar_fill]
            else:
                initial_fill_texts = [""]

            selector, add_btn, rows_container, symbolic_edit, fill_edits = (
                self._build_single_fill_list_editor(
                    fill_container,
                    fill_layout,
                    list_label="指定文本",
                    initial_mode=FILL_MODE_AI if fill_ai_enabled else fill_mode,
                    min_value=range_min,
                    max_value=range_max,
                    initial_texts=initial_fill_texts,
                    placeholder_text="请输入补充内容",
                    symbolic_placeholders=_OPTION_FILL_PLACEHOLDERS,
                )
            )
            card_layout.addWidget(fill_container)
            option_fill_edits[opt_idx] = fill_edits
            option_fill_states[opt_idx] = {
                "edits": fill_edits,
                "add_btn": add_btn,
                "rows_container": rows_container,
                "symbolic_edit": symbolic_edit,
                "initial_texts": [edit.text() for edit in fill_edits],
                "initial_value": raw_fill_value
                if fill_mode == _TEXT_RANDOM_NONE and not fill_ai_enabled
                else None,
                "group": selector.group_proxy(),
                "min_edit": selector.min_edit,
                "max_edit": selector.max_edit,
                "ai_cb": selector.ai_proxy(),
                "selector": selector,
            }

        self.slider_map[idx] = sliders
        if option_fill_edits:
            self.option_fill_edit_map[idx] = option_fill_edits
        if option_fill_states:
            self.option_fill_state_map[idx] = option_fill_states
        if entry.question_type in ("single", "dropdown", "scale", "score"):
            self._add_ratio_preview_label(
                card, card_layout, sliders, option_texts, "预计占比（仅供参考）："
            )
        if preset_seg is not None:
            self._wire_bias_preset_sliders(preset_seg, sliders)
