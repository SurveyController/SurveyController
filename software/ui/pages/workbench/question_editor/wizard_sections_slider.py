from typing import TYPE_CHECKING, Any, Dict, List, Tuple, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, InfoBadge, LineEdit, PushButton, SegmentedWidget
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.helpers.theme_style import apply_font
from software.ui.widgets.no_wheel import NoWheelSlider

from .constants import ANSWER_WEIGHT_MAX, ANSWER_WEIGHT_MIN, MULTIPLE_OPTION_WEIGHT_MAX
from .fill_mode_selector import (
    FILL_MODE_AI,
    FILL_MODE_ID_CARD,
    FILL_MODE_MOBILE,
    FILL_MODE_NAME,
    FillModeSelector,
)
from .psycho_config import entry_supports_psycho_presets
from .utils import _apply_label_color
from .wizard_sections_common import _TEXT_RANDOM_NONE


class WizardSectionsSliderMixin:
    if TYPE_CHECKING:
        entries: List[QuestionEntry]
        bias_preset_map: Dict[int, Any]
        slider_map: Dict[int, List[NoWheelSlider]]
        option_fill_edit_map: Dict[int, Dict[int, List[LineEdit]]]
        option_fill_state_map: Dict[int, Dict[int, Dict[str, Any]]]

        def _resolve_slider_bounds(self, idx: int, entry: QuestionEntry) -> tuple[int, int]: ...
        def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
        @staticmethod
        def _normalize_fillable_option_indices(
            raw_indices: Any, option_count: int
        ) -> List[int]: ...
        @staticmethod
        def _resolve_option_fill_mode(raw_value: Any) -> tuple[str, bool]: ...
        @staticmethod
        def _resolve_option_fill_int_range(
            raw_value: Any,
        ) -> tuple[int | None, int | None]: ...
        def _add_ratio_preview_label(
            self,
            parent: QWidget,
            target_layout: QVBoxLayout,
            sliders: List[NoWheelSlider],
            option_names: List[str],
            prefix: str,
        ) -> BodyLabel: ...
        @staticmethod
        def _build_weight_slider_row(
            parent: QWidget,
            *,
            header_widgets: List[Tuple[QWidget, int]],
            slider_min: int,
            slider_max: int,
            slider_value: int,
            show_percent: bool = False,
        ) -> Tuple[QWidget, NoWheelSlider]: ...
        @staticmethod
        def _build_bias_preset_row(
            parent: QWidget, target_layout: QVBoxLayout, current_bias: str
        ) -> SegmentedWidget: ...
        @staticmethod
        def _wire_bias_preset_sliders(
            seg: SegmentedWidget, sliders: List[NoWheelSlider]
        ) -> None: ...
        @staticmethod
        def _build_single_fill_list_editor(
            parent: QWidget,
            target_layout: QVBoxLayout,
            *,
            list_label: str,
            initial_mode: str,
            min_value: int | None,
            max_value: int | None,
            initial_texts: List[str],
            placeholder_text: str,
            symbolic_placeholders: Dict[str, str],
            strip_default_text: str | None = None,
            on_mode_changed: Any = None,
        ) -> Tuple[FillModeSelector, PushButton, QWidget, LineEdit, List[LineEdit]]: ...
        def _build_media_text_widget(
            self,
            parent: QWidget,
            *,
            idx: int,
            scope: str,
            media_index: int | None,
            text: str,
            text_width: int,
            font_style: str,
        ) -> QWidget: ...

    def _build_slider_section(
        self,
        idx: int,
        entry: QuestionEntry,
        card: CardWidget,
        card_layout: QVBoxLayout,
        option_texts: List[str],
    ) -> None:
        slider_min, slider_max = (0, 100)
        if entry.question_type == "slider":
            slider_min, slider_max = self._resolve_slider_bounds(idx, entry)
        options = max(1, int(entry.option_count or 1))

        preset_seg = None
        if entry_supports_psycho_presets(entry, option_texts):
            current_bias = getattr(entry, "psycho_bias", "custom") or "custom"
            preset_seg = self._build_bias_preset_row(card, card_layout, current_bias)
            self.bias_preset_map[idx] = preset_seg
        if entry.question_type == "multiple":
            default_weight = 50
        elif entry.question_type == "slider":
            default_weight = int(round((slider_min + slider_max) / 2))
        else:
            default_weight = 1
        raw_weights: Any = entry.custom_weights
        if not isinstance(raw_weights, (list, tuple)) or not raw_weights:
            raw_weights = (
                entry.probabilities if isinstance(entry.probabilities, (list, tuple)) else []
            )
        weights = cast(List[float], list(raw_weights or []))
        if len(weights) < options:
            weights += [default_weight] * (options - len(weights))

        sliders: List[NoWheelSlider] = []
        is_multiple = entry.question_type == "multiple"
        if entry.question_type == "slider":
            range_min_v, range_max_v = slider_min, slider_max
        elif is_multiple:
            range_min_v, range_max_v = ANSWER_WEIGHT_MIN, MULTIPLE_OPTION_WEIGHT_MAX
        else:
            range_min_v, range_max_v = ANSWER_WEIGHT_MIN, ANSWER_WEIGHT_MAX

        jump_map: Dict[int, int] = {}
        info_entry = self._get_entry_info(idx)
        fillable_option_indices = self._normalize_fillable_option_indices(
            info_entry.get("fillable_options"), options
        ) or self._normalize_fillable_option_indices(
            getattr(entry, "fillable_option_indices", None), options
        )
        fillable_option_set = set(fillable_option_indices)
        saved_option_fill_texts = list(getattr(entry, "option_fill_texts", []) or [])
        option_fill_edits: Dict[int, List[LineEdit]] = {}
        option_fill_states: Dict[int, Dict[str, Any]] = {}
        for rule in info_entry.get("jump_rules") or []:
            oi, jt = rule.get("option_index"), rule.get("jumpto")
            if oi is not None and jt is not None:
                jump_map[oi] = jt

        has_jump = bool(info_entry.get("has_jump"))
        for opt_idx in range(options):
            num_label = BodyLabel(f"{opt_idx + 1}.", card)
            num_label.setFixedWidth(24)
            apply_font(num_label, px=12)
            _apply_label_color(num_label, "#888888", "#a6a6a6")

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
            header_widgets: List[Tuple[QWidget, int]] = [(num_label, 0), (option_widget, 0)]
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

            opt_widget, slider = self._build_weight_slider_row(
                card,
                header_widgets=header_widgets,
                slider_min=range_min_v,
                slider_max=range_max_v,
                slider_value=int(weights[opt_idx]),
                show_percent=is_multiple,
            )
            card_layout.addWidget(opt_widget)
            sliders.append(slider)

            if opt_idx in fillable_option_set:
                raw_fill_value = (
                    saved_option_fill_texts[opt_idx]
                    if opt_idx < len(saved_option_fill_texts)
                    else None
                )
                scalar_fill = raw_fill_value if isinstance(raw_fill_value, str) else None
                fill_mode, fill_ai_enabled = self._resolve_option_fill_mode(scalar_fill)
                range_min, range_max = self._resolve_option_fill_int_range(scalar_fill)

                fill_container = QWidget(card)
                fill_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
                fill_container.setAutoFillBackground(False)
                fill_layout = QVBoxLayout(fill_container)
                fill_layout.setContentsMargins(18, 2, 0, 6)
                fill_layout.setSpacing(4)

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
                        symbolic_placeholders={
                            FILL_MODE_AI: "AI 生成",
                            FILL_MODE_NAME: "随机姓名",
                            FILL_MODE_MOBILE: "随机手机号",
                            FILL_MODE_ID_CARD: "随机身份证",
                        },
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
