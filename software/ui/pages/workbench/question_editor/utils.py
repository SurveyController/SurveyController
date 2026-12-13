from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QLabel
from qfluentwidgets import LineEdit
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_meta

from software.application.run_plan import question_id
from software.core.config.codec import set_question_id
from software.providers.common import (
    SURVEY_PROVIDER_WJX,
    normalize_survey_provider,
)
from software.ui.helpers.theme_style import apply_text_color
from software.ui.widgets.no_wheel import NoWheelSlider


def _shorten_text(text: str, limit: int = 80) -> str:
    if not text:
        return ""
    text = str(text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _apply_label_color(label: QLabel, light: str, dark: str) -> None:
    apply_text_color(label, light, dark)


class _SliderInputValidator(QIntValidator):
    def __init__(self, slider: NoWheelSlider, edit: LineEdit) -> None:
        super().__init__(slider.minimum(), slider.maximum(), edit)
        self._slider = slider

    def fixup(self, text: str) -> str:
        value, valid = self.locale().toInt(text)
        if not valid:
            return str(self._slider.value())
        return str(max(self.bottom(), min(self.top(), value)))


def _bind_slider_input(slider: NoWheelSlider, edit: LineEdit) -> None:
    validator = _SliderInputValidator(slider, edit)
    edit.setValidator(validator)

    def sync_edit(value: int) -> None:
        with QSignalBlocker(edit):
            edit.setText(str(value))

    def sync_slider_live(text: str) -> None:
        value, valid = validator.locale().toInt(text)
        if valid and validator.bottom() <= value <= validator.top():
            slider.setValue(value)

    def sync_slider_final() -> None:
        sync_slider_live(edit.text())
        sync_edit(slider.value())

    slider.valueChanged.connect(sync_edit)
    edit.textChanged.connect(sync_slider_live)
    edit.editingFinished.connect(sync_slider_final)


def _normalize_question_num(raw: Any) -> int | None:
    try:
        if raw is None:
            return None
        return int(raw)
    except Exception:
        return None


def resolve_config_question_num(info: Any, fallback: Any = None) -> int | None:
    raw_num = None
    try:
        raw_num = info.get("num") if hasattr(info, "get") else getattr(info, "num", None)
    except Exception:
        raw_num = None
    normalized = _normalize_question_num(raw_num)
    if normalized is not None:
        return normalized
    return _normalize_question_num(fallback)


def _normalize_question_title(raw: Any) -> str:
    try:
        text = str(raw or "").strip()
    except Exception:
        return ""
    if not text:
        return ""
    return "".join(text.split())


def _normalize_provider_key(raw_provider: Any, raw_question_id: Any) -> tuple[str, str] | None:
    provider = normalize_survey_provider(raw_provider, default=SURVEY_PROVIDER_WJX)
    question_id = str(raw_question_id or "").strip()
    if not question_id:
        return None
    return provider, question_id


def _build_entry_info_fallback(entry: QuestionEntry) -> SurveyQuestionMeta:
    question_type = str(entry.question_type or "").strip()
    is_location = bool(entry.is_location)
    info: dict[str, Any] = {
        "provider": normalize_survey_provider(
            entry.survey_provider,
            default=SURVEY_PROVIDER_WJX,
        ),
        "title": str(entry.question_title or "").strip(),
        "question_type": question_type,
        "options": int(max(0, entry.option_count or 0)),
        "rows": int(max(1, entry.rows or 1)),
        "is_location": is_location,
        "is_multi_text": question_type == "multi_text",
        "is_text_like": question_type in {"text", "multi_text"} and not is_location,
    }
    if question_type == "multi_text":
        info["text_inputs"] = max(
            2,
            len(entry.multi_text_blank_modes or []),
            len(entry.multi_text_blank_ai_flags or []),
            len(entry.multi_text_blank_int_ranges or []),
        )
    elif question_type == "text" and not is_location:
        info["text_inputs"] = 1
    elif is_location:
        info["text_inputs"] = 0
    raw_fillable_options = entry.fillable_option_indices
    if isinstance(raw_fillable_options, list):
        fillable_options: list[int] = []
        seen = set()
        option_count = int(info.get("options") or 0)
        for raw in raw_fillable_options:
            try:
                index = int(raw)
            except Exception:
                continue
            if index < 0 or (option_count > 0 and index >= option_count) or index in seen:
                continue
            seen.add(index)
            fillable_options.append(index)
        if fillable_options:
            info["fillable_options"] = fillable_options
    question_num = _normalize_question_num(entry.question_num)
    if question_num is not None:
        info["num"] = question_num
    display_num = _normalize_question_num(getattr(entry, "display_question_num", None))
    if display_num is not None:
        info["display_num"] = display_num
    provider_question_id = str(entry.provider_question_id or "").strip()
    if provider_question_id:
        info["provider_question_id"] = provider_question_id
    provider_page_id = str(entry.provider_page_id or "").strip()
    if provider_page_id:
        info["provider_page_id"] = provider_page_id
    return ensure_survey_question_meta(info)


def _align_legacy_entry_info(
    entries: Sequence[QuestionEntry],
    questions_info: Sequence[SurveyQuestionMeta | Mapping[str, Any]] | None,
) -> list[SurveyQuestionMeta]:

    selectable_info: list[SurveyQuestionMeta] = []
    provider_map: dict[tuple[str, str], list[int]] = {}
    stable_id_map: dict[str, list[int]] = {}
    question_num_map: dict[int, list[int]] = {}
    title_map: dict[str, list[int]] = {}

    for info_index, raw_item in enumerate(questions_info or [], start=1):
        if not isinstance(raw_item, (Mapping, SurveyQuestionMeta)):
            continue
        item = (
            raw_item
            if isinstance(raw_item, SurveyQuestionMeta)
            else ensure_survey_question_meta(raw_item, index=info_index)
        )
        if bool(item.is_description) or bool(item.unsupported):
            continue
        info_index = len(selectable_info)
        selectable_info.append(item)

        stable_id_map.setdefault(question_id(item), []).append(info_index)

        provider_key = _normalize_provider_key(item.provider, item.provider_question_id)
        if provider_key:
            provider_map.setdefault(provider_key, []).append(info_index)

        question_num = _normalize_question_num(item.num)
        if question_num is not None:
            question_num_map.setdefault(question_num, []).append(info_index)

        title_key = _normalize_question_title(item.title)
        if title_key:
            title_map.setdefault(title_key, []).append(info_index)

    unused_indices = set(range(len(selectable_info)))
    aligned_info: list[SurveyQuestionMeta] = []

    def _take_first(
        indices: list[int] | None,
    ) -> SurveyQuestionMeta | None:
        if not indices:
            return None
        for candidate in indices:
            if candidate in unused_indices:
                unused_indices.remove(candidate)
                return selectable_info[candidate]
        return None

    for idx, entry in enumerate(entries or []):
        matched_info: SurveyQuestionMeta | None = None

        stable_id = str(getattr(entry, "question_id", "") or "").strip()
        if stable_id:
            matched_info = _take_first(stable_id_map.get(stable_id))

        provider_key = _normalize_provider_key(
            entry.survey_provider,
            entry.provider_question_id,
        )
        if matched_info is None and provider_key:
            matched_info = _take_first(provider_map.get(provider_key))

        if matched_info is None:
            matched_info = _take_first(stable_id_map.get(question_id(entry)))

        if matched_info is None:
            question_num = _normalize_question_num(entry.question_num)
            if question_num is not None:
                matched_info = _take_first(question_num_map.get(question_num))

        if matched_info is None:
            title_key = _normalize_question_title(entry.question_title)
            if title_key:
                matched_info = _take_first(title_map.get(title_key))

        if matched_info is None and idx in unused_indices:
            unused_indices.remove(idx)
            matched_info = selectable_info[idx]

        aligned_info.append(matched_info or _build_entry_info_fallback(entry))

    return aligned_info


def migrate_question_ids(
    entries: Sequence[QuestionEntry],
    questions_info: Sequence[SurveyQuestionMeta | Mapping[str, Any]] | None,
) -> None:
    normalized_info = list(questions_info or [])
    aligned_info = _align_legacy_entry_info(entries, normalized_info)
    source_by_num_title: dict[tuple[int | None, str], list[tuple[Any, tuple[str, str] | None]]] = {}
    for item in normalized_info:
        if not getattr(item, "question_id", None):
            set_question_id(item, uuid4().hex)
        num_key = _normalize_question_num(getattr(item, "num", None))
        title_key = _normalize_question_title(getattr(item, "title", None))
        provider_key = _normalize_provider_key(
            getattr(item, "provider", None),
            getattr(item, "provider_question_id", None),
        )
        source_by_num_title.setdefault((num_key, title_key), []).append((item, provider_key))
    for entry, info in zip(entries or [], aligned_info, strict=False):
        entry_id = str(getattr(entry, "question_id", "") or "").strip()
        info_id = str(getattr(info, "question_id", "") or "").strip()
        stable_id = entry_id or info_id or uuid4().hex
        if not entry_id:
            set_question_id(entry, stable_id)
        set_question_id(info, stable_id)
        info_provider_key = _normalize_provider_key(
            getattr(info, "provider", None), getattr(info, "provider_question_id", None)
        )
        key = (
            _normalize_question_num(getattr(info, "num", None)),
            _normalize_question_title(getattr(info, "title", None)),
        )
        for source_item, source_provider_key in source_by_num_title.get(key, ()):
            if not source_provider_key or source_provider_key == info_provider_key:
                set_question_id(source_item, stable_id)


def build_entry_info_list(
    entries: Sequence[QuestionEntry],
    questions_info: Sequence[SurveyQuestionMeta | Mapping[str, Any]] | None,
) -> list[SurveyQuestionMeta]:
    by_id: dict[str, SurveyQuestionMeta | Mapping[str, Any]] = {}
    for item in questions_info or []:
        if not isinstance(item, (Mapping, SurveyQuestionMeta)):
            continue
        stable_id = str(
            item.get("question_id", "")
            if isinstance(item, Mapping)
            else getattr(item, "question_id", "")
        ).strip()
        if stable_id:
            by_id[stable_id] = item
    legacy: list[SurveyQuestionMeta] | None = None
    aligned: list[SurveyQuestionMeta] = []
    for index, entry in enumerate(entries or []):
        stable_id = str(getattr(entry, "question_id", "") or "").strip()
        item = by_id.get(stable_id) if stable_id else None
        if item is None:
            if legacy is None:
                legacy = _align_legacy_entry_info(entries, questions_info)
            aligned.append(legacy[index])
        elif isinstance(item, SurveyQuestionMeta):
            aligned.append(item)
        else:
            aligned.append(ensure_survey_question_meta(item))
    return aligned
