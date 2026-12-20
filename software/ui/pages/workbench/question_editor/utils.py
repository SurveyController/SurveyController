from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QLabel
from qfluentwidgets import LineEdit
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_meta

from software.application.run_plan import question_id
from software.core.config.codec import set_question_id
from software.providers.common import SURVEY_PROVIDER_WJX, normalize_survey_provider
from software.ui.helpers.theme_style import apply_text_color
from software.ui.widgets.no_wheel import NoWheelSlider


def _shorten_text(text: str, limit: int = 80) -> str:
    if not text:
        return ""
    text = str(text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _apply_label_color(label: QLabel, light: str, dark: str) -> None:
    apply_text_color(label, light, dark)


class _SliderInputValidator(QIntValidator):
    def __init__(self, slider: NoWheelSlider, edit: LineEdit) -> None:
        super().__init__(slider.minimum(), slider.maximum(), edit)
        self._slider = slider

    def fixup(self, text: str) -> str:
        value, valid = self.locale().toInt(text)
        return (
            str(max(self.bottom(), min(self.top(), value))) if valid else str(self._slider.value())
        )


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

    slider.valueChanged.connect(sync_edit)
    edit.textChanged.connect(sync_slider_live)
    edit.editingFinished.connect(lambda: (sync_slider_live(edit.text()), sync_edit(slider.value())))


def _normalize_question_num(raw: object) -> int | None:
    if not isinstance(raw, (str, int, float)):
        return None
    try:
        return None if raw is None else int(raw)
    except Exception:
        return None


def resolve_config_question_num(
    info: SurveyQuestionMeta | Mapping[str, object] | None, fallback: int | str | None = None
) -> int | None:
    for key in ("display_num", "num"):
        raw_num = info.get(key) if isinstance(info, Mapping) else getattr(info, key, None)
        normalized = _normalize_question_num(raw_num)
        if normalized is not None and normalized > 0:
            return normalized
    return _normalize_question_num(fallback)


def _normalize_question_title(raw: int | str | None) -> str:
    try:
        return "".join(str(raw or "").split())
    except Exception:
        return ""


def _normalize_provider_key(
    raw_provider: str | None, raw_question_id: str | None
) -> tuple[str, str] | None:
    qid = str(raw_question_id or "").strip()
    return (
        (normalize_survey_provider(raw_provider, default=SURVEY_PROVIDER_WJX), qid) if qid else None
    )


def _build_entry_info_fallback(entry: QuestionEntry) -> SurveyQuestionMeta:
    qtype = str(entry.question_type or "").strip()
    is_loc = bool(entry.is_location)
    opt_count = int(max(0, entry.option_count or 0))
    info: dict[str, object] = {
        "provider": normalize_survey_provider(entry.survey_provider, default=SURVEY_PROVIDER_WJX),
        "title": str(entry.question_title or "").strip(),
        "question_type": qtype,
        "options": opt_count,
        "rows": int(max(1, entry.rows or 1)),
        "is_location": is_loc,
        "is_multi_text": qtype == "multi_text",
        "is_text_like": qtype in {"text", "multi_text"} and not is_loc,
    }
    if qtype == "multi_text":
        info["text_inputs"] = max(
            2,
            len(entry.multi_text_blank_modes or []),
            len(entry.multi_text_blank_ai_flags or []),
            len(entry.multi_text_blank_int_ranges or []),
        )
    elif qtype == "text" and not is_loc:
        info["text_inputs"] = 1
    elif is_loc:
        info["text_inputs"] = 0

    if isinstance(entry.fillable_option_indices, list):
        seen: set[int] = set()
        fillable: list[int] = []
        for raw in entry.fillable_option_indices:
            try:
                index = int(raw)
            except Exception:
                continue
            if index >= 0 and (opt_count <= 0 or index < opt_count) and index not in seen:
                seen.add(index)
                fillable.append(index)
        if fillable:
            info["fillable_options"] = fillable

    info.update(
        {
            key: val
            for key, val in (
                ("num", _normalize_question_num(entry.question_num)),
                (
                    "display_num",
                    _normalize_question_num(getattr(entry, "display_question_num", None)),
                ),
            )
            if val is not None
        }
    )
    info.update(
        {
            key: s
            for key, raw_s in (
                ("provider_question_id", entry.provider_question_id),
                ("provider_page_id", entry.provider_page_id),
            )
            if (s := str(raw_s or "").strip())
        }
    )
    return ensure_survey_question_meta(info)


def _align_legacy_entry_info(
    entries: Sequence[QuestionEntry],
    questions_info: Sequence[SurveyQuestionMeta | Mapping[str, object]] | None,
) -> list[SurveyQuestionMeta]:
    selectable: list[SurveyQuestionMeta] = []
    provider_map: dict[tuple[str, str], list[int]] = {}
    stable_id_map: dict[str, list[int]] = {}
    qnum_map: dict[int, list[int]] = {}
    title_map: dict[str, list[int]] = {}

    for i, raw_item in enumerate(questions_info or [], start=1):
        if not isinstance(raw_item, (Mapping, SurveyQuestionMeta)):
            continue
        item = (
            raw_item
            if isinstance(raw_item, SurveyQuestionMeta)
            else ensure_survey_question_meta(raw_item, index=i)
        )
        if bool(item.is_description) or bool(item.unsupported):
            continue
        pos = len(selectable)
        selectable.append(item)
        stable_id_map.setdefault(question_id(item), []).append(pos)
        if pk := _normalize_provider_key(item.provider, item.provider_question_id):
            provider_map.setdefault(pk, []).append(pos)
        if (qn := _normalize_question_num(item.num)) is not None:
            qnum_map.setdefault(qn, []).append(pos)
        if tk := _normalize_question_title(item.title):
            title_map.setdefault(tk, []).append(pos)

    unused = set(range(len(selectable)))

    def _take(indices: list[int] | None) -> SurveyQuestionMeta | None:
        for c in indices or ():
            if c in unused:
                unused.remove(c)
                return selectable[c]
        return None

    aligned: list[SurveyQuestionMeta] = []
    for idx, entry in enumerate(entries or []):
        matched = (
            (
                _take(stable_id_map.get(sid))
                if (sid := str(getattr(entry, "question_id", "") or "").strip())
                else None
            )
            or (
                _take(provider_map.get(pk))
                if (
                    pk := _normalize_provider_key(entry.survey_provider, entry.provider_question_id)
                )
                else None
            )
            or _take(stable_id_map.get(question_id(entry)))
            or (
                _take(qnum_map.get(qn))
                if (qn := _normalize_question_num(entry.question_num)) is not None
                else None
            )
            or (
                _take(title_map.get(tk))
                if (tk := _normalize_question_title(entry.question_title))
                else None
            )
        )
        if matched is None and idx in unused:
            unused.remove(idx)
            matched = selectable[idx]
        aligned.append(matched or _build_entry_info_fallback(entry))
    return aligned


def migrate_question_ids(
    entries: Sequence[QuestionEntry],
    questions_info: Sequence[SurveyQuestionMeta | Mapping[str, object]] | None,
) -> None:
    normalized_info = list(questions_info or [])
    aligned_info = _align_legacy_entry_info(entries, normalized_info)
    source_by_num_title: dict[
        tuple[int | None, str],
        list[tuple[SurveyQuestionMeta | Mapping[str, object], tuple[str, str] | None]],
    ] = {}
    for item in normalized_info:
        if not getattr(item, "question_id", None):
            set_question_id(item, uuid4().hex)
        key = (
            _normalize_question_num(getattr(item, "num", None)),
            _normalize_question_title(getattr(item, "title", None)),
        )
        pk = _normalize_provider_key(
            getattr(item, "provider", None), getattr(item, "provider_question_id", None)
        )
        source_by_num_title.setdefault(key, []).append((item, pk))
    for entry, info in zip(entries or [], aligned_info, strict=False):
        entry_id = str(getattr(entry, "question_id", "") or "").strip()
        stable_id = entry_id or str(getattr(info, "question_id", "") or "").strip() or uuid4().hex
        if not entry_id:
            set_question_id(entry, stable_id)
        set_question_id(info, stable_id)
        info_pk = _normalize_provider_key(
            getattr(info, "provider", None), getattr(info, "provider_question_id", None)
        )
        key = (
            _normalize_question_num(getattr(info, "num", None)),
            _normalize_question_title(getattr(info, "title", None)),
        )
        for src_item, src_pk in source_by_num_title.get(key, ()):
            if not src_pk or src_pk == info_pk:
                set_question_id(src_item, stable_id)


def build_entry_info_list(
    entries: Sequence[QuestionEntry],
    questions_info: Sequence[SurveyQuestionMeta | Mapping[str, object]] | None,
) -> list[SurveyQuestionMeta]:
    by_id: dict[str, SurveyQuestionMeta | Mapping[str, object]] = {}
    for item in questions_info or []:
        if not isinstance(item, (Mapping, SurveyQuestionMeta)):
            continue
        sid = str(
            item.get("question_id", "")
            if isinstance(item, Mapping)
            else getattr(item, "question_id", "")
        ).strip()
        if sid:
            by_id[sid] = item
    legacy: list[SurveyQuestionMeta] | None = None
    aligned: list[SurveyQuestionMeta] = []
    for index, entry in enumerate(entries or []):
        sid = str(getattr(entry, "question_id", "") or "").strip()
        item = by_id.get(sid) if sid else None
        if item is None:
            if legacy is None:
                legacy = _align_legacy_entry_info(entries, questions_info)
            aligned.append(legacy[index])
        elif isinstance(item, SurveyQuestionMeta):
            aligned.append(item)
        else:
            aligned.append(ensure_survey_question_meta(item))
    return aligned
