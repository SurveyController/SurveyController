from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from PySide6.QtWidgets import QWidget
from qfluentwidgets import LineEdit
from surveycore.core.questions.utils import try_parse_random_int_range
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.widgets.no_wheel import NoWheelSlider

from .multilevel_editor import MultilevelDropdownEditor
from .utils import _shorten_text

if TYPE_CHECKING:
    from surveycore.core.questions.config import QuestionEntry

    from .editor_types import AttachedSelectConfig, OptionFillState


class WizardValidationHost(Protocol):
    text_random_mode_map: dict[int, str]
    text_random_int_min_edit_map: dict[int, LineEdit]
    text_random_int_max_edit_map: dict[int, LineEdit]
    multi_text_blank_integer_range_edits: dict[int, list[tuple[LineEdit, LineEdit]]]
    option_fill_state_map: dict[int, dict[int, OptionFillState]]
    slider_map: dict[int, list[NoWheelSlider]]
    multilevel_map: dict[int, MultilevelDropdownEditor]
    matrix_row_slider_map: dict[int, list[list[NoWheelSlider]]]
    attached_select_slider_map: dict[int, list[AttachedSelectConfig]]
    entries: list[QuestionEntry]

    def _format_question_label(self, idx: int) -> str: ...
    def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
    def _show_validation_error(
        self, message: str, idx: int, focus_widget: QWidget | None = None
    ) -> None: ...
    def get_multi_text_blank_modes(self) -> dict[int, list[str]]: ...


def validate_before_accept(host: WizardValidationHost) -> bool:
    return validate_random_integer_inputs(host) and validate_non_zero_weights(host)


def _check_int_range(
    host: WizardValidationHost,
    idx: int,
    min_edit: LineEdit | QWidget | None,
    max_edit: LineEdit | QWidget | None,
    prefix: str,
) -> bool:
    raw = [
        min_edit.text().strip() if isinstance(min_edit, LineEdit) else "",
        max_edit.text().strip() if isinstance(max_edit, LineEdit) else "",
    ]
    if try_parse_random_int_range(raw) is None:
        host._show_validation_error(
            f"{prefix}随机整数范围未填写完整，请输入最小值和最大值。", idx, min_edit or max_edit
        )
        return False
    return True


def validate_random_integer_inputs(host: WizardValidationHost) -> bool:
    for idx, mode in host.text_random_mode_map.items():
        if str(mode or "").strip().lower() == "integer" and not _check_int_range(
            host,
            idx,
            host.text_random_int_min_edit_map.get(idx),
            host.text_random_int_max_edit_map.get(idx),
            f"{host._format_question_label(idx)}的",
        ):
            return False

    for idx, modes in host.get_multi_text_blank_modes().items():
        edits = host.multi_text_blank_integer_range_edits.get(idx, [])
        for blank_idx, mode in enumerate(modes):
            if str(mode or "").strip().lower() != "integer":
                continue
            lo, hi = edits[blank_idx] if blank_idx < len(edits) else (None, None)
            if not _check_int_range(
                host, idx, lo, hi, f"{host._format_question_label(idx)}的填空{blank_idx + 1}"
            ):
                return False

    for idx, option_states in host.option_fill_state_map.items():
        for opt_idx, state in option_states.items():
            ai_cb, group = state.get("ai_cb"), state.get("group")
            if (ai_cb is not None and ai_cb.isChecked()) or group is None or group.checkedId() != 4:
                continue
            if not _check_int_range(
                host,
                idx,
                state.get("min_edit"),
                state.get("max_edit"),
                f"{host._format_question_label(idx)}的第{opt_idx + 1}个附加填空",
            ):
                return False
    return True


def validate_non_zero_weights(host: WizardValidationHost) -> bool:
    for idx, editor in host.multilevel_map.items():
        if message := editor.validation_message():
            host._show_validation_error(
                f"{host._format_question_label(idx)}：{message}。", idx, editor
            )
            return False

    for idx, sliders in host.slider_map.items():
        if sliders and not any(max(0, s.value()) > 0 for s in sliders):
            entry = host.entries[idx] if 0 <= idx < len(getattr(host, "entries", [])) else None
            label = (
                "多选概率"
                if str(getattr(entry, "question_type", "") or "").strip() == "multiple"
                else "选项配比"
            )
            host._show_validation_error(
                f"{host._format_question_label(idx)}的{label}不能全为0，请至少保留一个大于0的值。",
                idx,
                sliders[0],
            )
            return False

    for idx, row_sliders in host.matrix_row_slider_map.items():
        row_texts = host._get_entry_info(idx).get("row_texts")
        for row_idx, row in enumerate(row_sliders):
            if not row or any(max(0, s.value()) > 0 for s in row):
                continue
            row_name = f"第{row_idx + 1}行"
            if (
                isinstance(row_texts, list)
                and row_idx < len(row_texts)
                and (row_text := str(row_texts[row_idx] or "").strip())
            ):
                row_name = f"{row_name}（{_shorten_text(row_text, 24)}）"
            host._show_validation_error(
                f"{host._format_question_label(idx)}的{row_name}配比不能全为0，请至少保留一个大于0的值。",
                idx,
                row[0],
            )
            return False

    for idx, config_items in host.attached_select_slider_map.items():
        for item in config_items:
            sliders = item.get("sliders") or []
            if not sliders or any(max(0, s.value()) > 0 for s in sliders):
                continue
            opt_text = (
                str(item.get("option_text") or "").strip()
                or f"第{int(item.get('option_index', 0)) + 1}项"
            )
            host._show_validation_error(
                f"{host._format_question_label(idx)}里“{_shorten_text(opt_text, 28)}”对应的嵌入式下拉配比不能全为0，请至少保留一个大于0的值。",
                idx,
                sliders[0],
            )
            return False
    return True
