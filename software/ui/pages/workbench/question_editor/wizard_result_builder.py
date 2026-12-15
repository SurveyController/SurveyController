from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast, runtime_checkable

from PySide6.QtWidgets import QButtonGroup
from qfluentwidgets import ComboBox, LineEdit, SegmentedWidget
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.utils import (
    OPTION_FILL_AI_TOKEN,
    build_random_int_token,
    serialize_random_int_range,
)
from surveycore.models import OptionFillText
from surveycore.providers.contracts import SurveyQuestionMeta

from software.app.config import DEFAULT_FILL_TEXT
from software.ui.widgets.no_wheel import NoWheelSlider

from .multilevel_editor import MultilevelDropdownEditor
from .wizard_sections import (
    _TEXT_RANDOM_ID_CARD,
    _TEXT_RANDOM_ID_CARD_TOKEN,
    _TEXT_RANDOM_INTEGER,
    _TEXT_RANDOM_MOBILE,
    _TEXT_RANDOM_MOBILE_TOKEN,
    _TEXT_RANDOM_NAME,
    _TEXT_RANDOM_NAME_TOKEN,
    _TEXT_RANDOM_NONE,
)

if TYPE_CHECKING:
    from qfluentwidgets import CheckBox

    from .editor_types import (
        AttachedSelectConfig,
        AttachedSelectResult,
        OptionFillState,
        TextEditsValue,
        Weights,
    )
    from .fill_mode_selector import _AiFlagProxy

_ID_TO_TOKEN = {
    1: _TEXT_RANDOM_NAME_TOKEN,
    2: _TEXT_RANDOM_MOBILE_TOKEN,
    3: _TEXT_RANDOM_ID_CARD_TOKEN,
}
_ID_TO_MODE = {
    1: _TEXT_RANDOM_NAME,
    2: _TEXT_RANDOM_MOBILE,
    3: _TEXT_RANDOM_ID_CARD,
    4: _TEXT_RANDOM_INTEGER,
}


class WizardResultSource(Protocol):
    slider_map: dict[int, list[NoWheelSlider]]
    multilevel_map: dict[int, MultilevelDropdownEditor]
    matrix_row_slider_map: dict[int, list[list[NoWheelSlider]]]
    text_edit_map: dict[int, TextEditsValue]
    location_combo_map: dict[int, list[ComboBox]]
    text_random_mode_map: dict[int, str]
    text_random_int_min_edit_map: dict[int, LineEdit]
    text_random_int_max_edit_map: dict[int, LineEdit]
    multi_text_blank_integer_range_edits: dict[int, list[tuple[LineEdit, LineEdit]]]
    option_fill_state_map: dict[int, dict[int, OptionFillState]]
    attached_select_slider_map: dict[int, list[AttachedSelectConfig]]
    bias_preset_map: dict[int, SegmentedWidget | list[SegmentedWidget]]
    ai_check_map: dict[int, _AiFlagProxy | CheckBox]
    entries: list[QuestionEntry]

    def _format_question_label(self, idx: int) -> str: ...
    def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...


def get_results(source: WizardResultSource) -> dict[int, Weights]:
    result: dict[int, Weights] = {
        idx: ed.get_weights() for idx, ed in source.multilevel_map.items()
    }
    for idx, sliders in source.slider_map.items():
        weights = [max(0, s.value()) for s in sliders]
        if weights and not any(w > 0 for w in weights):
            entry = source.entries[idx] if 0 <= idx < len(getattr(source, "entries", [])) else None
            label = (
                "多选概率"
                if str(getattr(entry, "question_type", "") or "").strip() == "multiple"
                else "选项配比"
            )
            raise ValueError(f"{source._format_question_label(idx)}的{label}不能全为0。")
        result[idx] = weights

    for idx, row_sliders in source.matrix_row_slider_map.items():
        row_weights: list[list[int]] = []
        for row_idx, row in enumerate(row_sliders):
            weights = [max(0, s.value()) for s in row]
            if weights and not any(w > 0 for w in weights):
                raise ValueError(
                    f"{source._format_question_label(idx)}的第{row_idx + 1}行配比不能全为0。"
                )
            row_weights.append(weights)
        result[idx] = row_weights
    return result


def get_text_results(source: WizardResultSource) -> dict[int, list[str]]:
    from surveycore.core.questions.text_shared import MULTI_TEXT_DELIMITER

    result: dict[int, list[str]] = {}
    for idx, edits in source.text_edit_map.items():
        if edits and isinstance(edits[0], list):
            texts = [
                merged
                for row_edits in cast(list[list[LineEdit]], edits)
                if any(row_vals := [e.text().strip() for e in row_edits])
                and (merged := MULTI_TEXT_DELIMITER.join(row_vals))
            ]
        else:
            texts = [t for e in cast(list[LineEdit], edits) if (t := e.text().strip())]
        result[idx] = texts or [DEFAULT_FILL_TEXT]
    return result


def get_location_results(source: WizardResultSource) -> dict[int, list[str]]:
    result: dict[int, list[str]] = {}
    for idx, combos in getattr(source, "location_combo_map", {}).items():
        parts: list[str] = []
        for combo in list(combos or [])[:3]:
            try:
                text = str(combo.currentText() or "").strip()
            except Exception:
                text = ""
            parts.append("" if text == "自动选择" else text)
        result[idx] = [*parts, "", "", ""][:3]
    return result


def get_option_fill_results(source: WizardResultSource) -> dict[int, list[OptionFillText]]:
    result: dict[int, list[OptionFillText]] = {}
    for idx, state_map in source.option_fill_state_map.items():
        if not state_map:
            continue
        option_count = int(source._get_entry_info(idx).get("options") or 0)
        count = max(option_count, max(state_map.keys()) + 1, 0)
        values: list[OptionFillText] = [None] * count
        for option_index, state in state_map.items():
            if 0 <= option_index < count:
                values[option_index] = _build_option_fill_value(state)
        result[idx] = values
    return result


def get_text_random_modes(source: WizardResultSource) -> dict[int, str]:
    return dict(source.text_random_mode_map)


def get_text_random_int_ranges(source: WizardResultSource) -> dict[int, list[int]]:
    return {
        idx: serialize_random_int_range(
            [
                min_edit.text().strip(),
                max_edit.text().strip()
                if (max_edit := source.text_random_int_max_edit_map.get(idx))
                else "",
            ]
        )
        for idx, min_edit in source.text_random_int_min_edit_map.items()
    }


def get_multi_text_blank_modes(source: WizardResultSource) -> dict[int, list[str]]:
    groups_map = getattr(source, "multi_text_blank_radio_groups", None) or {}
    return {idx: [_resolve_random_mode(g) for g in groups] for idx, groups in groups_map.items()}


def get_multi_text_blank_int_ranges(source: WizardResultSource) -> dict[int, list[list[int]]]:
    return {
        idx: [
            serialize_random_int_range([lo.text().strip(), hi.text().strip()])
            for lo, hi in edit_pairs
        ]
        for idx, edit_pairs in source.multi_text_blank_integer_range_edits.items()
    }


def get_multi_text_blank_ai_flags(source: WizardResultSource) -> dict[int, list[bool]]:
    cb_map = getattr(source, "multi_text_blank_ai_checkboxes", None) or {}
    return {idx: [cb.isChecked() for cb in cbs] for idx, cbs in cb_map.items()}


def get_ai_flags(source: WizardResultSource) -> dict[int, bool]:
    return {
        idx: False
        if source.text_random_mode_map.get(idx, _TEXT_RANDOM_NONE) != _TEXT_RANDOM_NONE
        else cb.isChecked()
        for idx, cb in source.ai_check_map.items()
    }


def get_attached_select_results(
    source: WizardResultSource,
) -> dict[int, list[AttachedSelectResult]]:
    result: dict[int, list[AttachedSelectResult]] = {}
    for idx, config_items in source.attached_select_slider_map.items():
        serialized: list[AttachedSelectResult] = []
        for item in config_items:
            weights = [max(0, s.value()) for s in (item.get("sliders") or [])]
            if weights and not any(w > 0 for w in weights):
                opt = (
                    str(item.get("option_text") or "").strip()
                    or f"第{int(item.get('option_index', 0)) + 1}项"
                )
                raise ValueError(
                    f"{source._format_question_label(idx)}里“{opt}”对应的嵌入式下拉配比不能全为0。"
                )
            serialized.append(
                {
                    "option_index": int(item.get("option_index", 0)),
                    "option_text": str(item.get("option_text") or "").strip(),
                    "select_options": list(item.get("select_options") or []),
                    "weights": weights,
                }
            )
        result[idx] = serialized
    return result


def get_bias_presets(source: WizardResultSource) -> dict[int, str | list[str]]:
    return {
        idx: [_current_bias_value(w) for w in seg]
        if isinstance(seg, list)
        else _current_bias_value(seg)
        for idx, seg in source.bias_preset_map.items()
    }


def get_dimensions(source: WizardResultSource) -> dict[int, str | None]:
    result: dict[int, str | None] = {}
    for idx, entry in enumerate(source.entries):
        try:
            raw = str(getattr(entry, "dimension", "") or "").strip()
        except Exception:
            raw = ""
        result[idx] = raw or None
    return result


def _collapse_candidates(candidates: list[str]) -> OptionFillText:
    if len(candidates) > 1:
        return candidates
    return candidates[0] if candidates else None


def _build_option_fill_value(state: OptionFillState) -> OptionFillText:
    ai_cb = state.get("ai_cb")
    if ai_cb is not None and ai_cb.isChecked():
        return OPTION_FILL_AI_TOKEN

    group = state.get("group")
    checked_id = group.checkedId() if group is not None else 0
    if checked_id in _ID_TO_TOKEN:
        return _ID_TO_TOKEN[checked_id]
    if checked_id == 4:
        min_edit = state.get("min_edit")
        max_edit = state.get("max_edit")
        return build_random_int_token(
            min_edit.text().strip() if min_edit is not None else "",
            max_edit.text().strip() if max_edit is not None else "",
        )

    initial_value = state.get("initial_value")
    edits = state.get("edits")
    if edits is not None:
        current_texts = [e.text() for e in edits]
        if current_texts == state.get("initial_texts") and initial_value is not None:
            return initial_value
        return _collapse_candidates([t for raw in current_texts if (t := raw.strip())])

    edit = state.get("edit")
    if edit is None:
        return None
    raw_value = edit.toPlainText()
    if raw_value == state.get("initial_text") and initial_value is not None:
        return initial_value
    return _collapse_candidates([t for line in raw_value.splitlines() if (t := line.strip())])


def _resolve_random_mode(group: QButtonGroup) -> str:
    return _ID_TO_MODE.get(group.checkedId(), _TEXT_RANDOM_NONE)


@runtime_checkable
class _ComboValue(Protocol):
    def currentData(self) -> object: ...


@runtime_checkable
class _RouteValue(Protocol):
    def currentRouteKey(self) -> str | None: ...


def _current_bias_value(widget: _ComboValue | _RouteValue) -> str:
    if isinstance(widget, _ComboValue):
        return str(widget.currentData() or "custom")
    if isinstance(widget, _RouteValue):
        return str(widget.currentRouteKey() or "custom")
    return "custom"
