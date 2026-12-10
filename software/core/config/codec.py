from __future__ import annotations

import copy
import logging
from dataclasses import fields
from typing import Any

from surveycore.core.psychometrics.psychometric import normalize_target_alpha
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.consistency import normalize_rule_dict, sanitize_answer_rules
from surveycore.core.questions.utils import (
    resolve_prob_config,
    serialize_random_int_range,
    validate_option_fill_texts,
)
from surveycore.core.reverse_fill import (
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_FORMAT_WJX_SCORE,
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_FORMAT_WJX_TEXT,
)
from surveycore.core.user_agent import UserAgentProfile
from surveycore.providers.contracts import (
    SurveyQuestionMeta,
    clone_survey_question_metas,
    ensure_survey_question_metas,
    serialize_survey_question_metas,
)

from software.core.config.answer_datetime_window import normalize_answer_datetime_window
from software.core.config.schema import CONFIG_SCHEMA_VERSION, RuntimeConfig
from software.core.config.user_agents import (
    select_user_agent_from_ratios,
)
from software.logging.log_utils import log_suppressed_exception
from software.providers.common import (
    SURVEY_PROVIDER_WJX,
    detect_survey_provider,
    ensure_questions_provider_fields,
    normalize_survey_provider,
)

_TEXT_RANDOM_MODES = {"none", "name", "mobile", "id_card", "integer"}
_REVERSE_FILL_FORMATS = {
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_FORMAT_WJX_SCORE,
    REVERSE_FILL_FORMAT_WJX_TEXT,
}
DEFAULT_ANSWER_DURATION_RANGE_SECONDS = (60, 120)
MAX_ANSWER_DURATION_SECONDS = 30 * 60
_DEFAULT_RANDOM_UA_RATIOS = {"wechat": 33, "mobile": 33, "pc": 34}

__all__ = [
    "UserAgentProfile",
    "_select_user_agent_from_ratios",
    "build_runtime_config_snapshot",
    "clone_question_entries",
    "clone_questions_info",
    "deserialize_question_entry",
    "deserialize_runtime_config",
    "normalize_runtime_config_payload",
    "serialize_question_entry",
    "serialize_runtime_config",
]


_QUESTION_ENTRY_FIELDS = {
    "question_type",
    "probabilities",
    "texts",
    "rows",
    "option_count",
    "distribution_mode",
    "custom_weights",
    "question_num",
    "question_title",
    "survey_provider",
    "provider_question_id",
    "provider_page_id",
    "question_id",
    "ai_enabled",
    "multi_text_blank_modes",
    "multi_text_blank_ai_flags",
    "multi_text_blank_int_ranges",
    "text_random_mode",
    "text_random_int_range",
    "option_fill_texts",
    "fillable_option_indices",
    "attached_option_selects",
    "is_location",
    "location_parts",
    "dimension",
    "psycho_bias",
}

_SURVEY_QUESTION_META_FIELDS = {
    "num",
    "title",
    "display_num",
    "description",
    "type_code",
    "options",
    "rows",
    "row_texts",
    "page",
    "option_texts",
    "forced_option_index",
    "forced_option_text",
    "forced_texts",
    "fillable_options",
    "attached_option_selects",
    "has_attached_option_select",
    "is_location",
    "is_rating",
    "is_description",
    "rating_max",
    "text_inputs",
    "text_input_labels",
    "is_multi_text",
    "is_text_like",
    "is_slider_matrix",
    "has_jump",
    "jump_rules",
    "has_display_condition",
    "display_conditions",
    "has_dependent_display_logic",
    "controls_display_targets",
    "logic_parse_status",
    "question_media",
    "slider_min",
    "slider_max",
    "slider_step",
    "multi_min_limit",
    "multi_max_limit",
    "provider",
    "provider_question_id",
    "provider_page_id",
    "provider_type",
    "provider_page_raw",
    "unsupported",
    "unsupported_reason",
    "required",
    "question_id",
}

_RUNTIME_CONFIG_FIELDS = {
    field.name for field in fields(RuntimeConfig) if not field.name.startswith("_")
}
_RUNTIME_CONFIG_FIELDS.update({"question_entries", "questions_info"})
_LEGACY_CONFIG_ROOT_FIELDS = {
    "answers",
    "execution",
    "network",
    "psychometrics",
    "reverseFill",
    "schemaVersion",
    "survey",
}


def _coerce_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _normalize_user_agent_ratios(
    raw_ratios: Any, *, default: dict[str, int] = _DEFAULT_RANDOM_UA_RATIOS
) -> dict[str, int]:
    if not isinstance(raw_ratios, dict):
        return dict(default)

    ratios: dict[str, int] = {}
    for device_type in _DEFAULT_RANDOM_UA_RATIOS:
        value = _coerce_int(raw_ratios.get(device_type), 0)
        if value < 0 or value > 100:
            return dict(default)
        ratios[device_type] = value

    if sum(ratios.values()) != 100:
        return dict(default)
    return ratios


def _select_user_agent_from_ratios(
    ratios: dict[str, int],
    *,
    rng: Any = None,
) -> UserAgentProfile | None:
    return select_user_agent_from_ratios(ratios, rng=rng)


def _normalize_psycho_bias(data: dict[str, Any]) -> str:
    bias = str(data.get("psycho_bias") or "custom")
    if bias in ("left", "center", "right"):
        return bias
    return "custom"


def _normalize_multi_text_blank_modes(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    normalized: list[str] = []
    for item in raw:
        mode = str(item or "none").strip().lower()
        normalized.append(mode if mode in _TEXT_RANDOM_MODES else "none")
    return normalized


def _normalize_multi_text_blank_ai_flags(raw: Any) -> list[bool]:
    if not isinstance(raw, list):
        return []
    return [bool(item) for item in raw]


def _normalize_random_int_range(raw: Any) -> list[int]:
    if raw in (None, "", []):
        return []
    return serialize_random_int_range(raw)


def _normalize_multi_text_blank_int_ranges(raw: Any) -> list[list[int]]:
    if not isinstance(raw, list):
        return []
    return [_normalize_random_int_range(item) for item in raw]


def _legacy_answer_duration_to_range(value: int) -> tuple[int, int]:
    normalized = min(MAX_ANSWER_DURATION_SECONDS, max(0, int(value or 0)))
    if normalized <= 0:
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
    low = max(0, int(round(normalized * 0.9)))
    high = min(MAX_ANSWER_DURATION_SECONDS, max(low, int(round(normalized * 1.1))))
    return low, high


def _normalize_answer_duration_range(value: Any) -> tuple[int, int]:
    if value in (None, "", []):
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
    try:
        if isinstance(value, (list, tuple)):
            if len(value) >= 2:
                low = min(MAX_ANSWER_DURATION_SECONDS, max(0, int(value[0])))
                high = min(MAX_ANSWER_DURATION_SECONDS, max(low, int(value[1])))
                if low == 0 and high == 0:
                    return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
                if low == high:
                    return _legacy_answer_duration_to_range(low)
                return low, high
            if len(value) == 1:
                return _legacy_answer_duration_to_range(int(value[0]))
            return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
        return _legacy_answer_duration_to_range(int(value))
    except Exception as exc:
        log_suppressed_exception(
            "_normalize_answer_duration_range failure",
            exc,
            level=logging.WARNING,
        )
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS


def _normalize_dimension_value(raw: Any) -> str | None:
    try:
        text = str(raw or "").strip()
    except Exception:
        text = ""
    if not text or text == "未分组":
        return None
    return text


def _normalize_dimension_groups(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    groups: list[str] = []
    seen = set()
    for item in raw:
        normalized = _normalize_dimension_value(item)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        groups.append(normalized)
    return groups


def serialize_question_entry(entry) -> dict[str, Any]:
    mode = getattr(entry, "distribution_mode", None)
    if mode == "custom" and isinstance(entry.custom_weights, list) and entry.custom_weights:
        probabilities = entry.custom_weights
    else:
        probabilities = resolve_prob_config(
            entry.probabilities,
            entry.custom_weights,
            prefer_custom=mode == "custom",
        )
    raw_provider = getattr(entry, "survey_provider", None)
    provider = (
        raw_provider
        if raw_provider in ("wjx", "qq", "credamo")
        else normalize_survey_provider(raw_provider)
    )
    blank_modes = getattr(entry, "multi_text_blank_modes", None)
    blank_ai = getattr(entry, "multi_text_blank_ai_flags", None)
    blank_ranges = getattr(entry, "multi_text_blank_int_ranges", None)
    int_range = getattr(entry, "text_random_int_range", None)
    attached = getattr(entry, "attached_option_selects", None)
    loc_parts = getattr(entry, "location_parts", None)
    dim = getattr(entry, "dimension", None)
    return {
        "question_type": entry.question_type,
        "probabilities": probabilities,
        "texts": entry.texts,
        "rows": entry.rows,
        "option_count": entry.option_count,
        "distribution_mode": mode,
        "custom_weights": entry.custom_weights,
        "question_num": entry.question_num,
        "question_title": getattr(entry, "question_title", None),
        "survey_provider": provider,
        "provider_question_id": str(getattr(entry, "provider_question_id", None) or ""),
        "provider_page_id": str(getattr(entry, "provider_page_id", None) or ""),
        "question_id": str(getattr(entry, "question_id", None) or ""),
        "ai_enabled": bool(getattr(entry, "ai_enabled", False)),
        "multi_text_blank_modes": _normalize_multi_text_blank_modes(blank_modes)
        if blank_modes
        else [],
        "multi_text_blank_ai_flags": _normalize_multi_text_blank_ai_flags(blank_ai)
        if blank_ai
        else [],
        "multi_text_blank_int_ranges": _normalize_multi_text_blank_int_ranges(blank_ranges)
        if blank_ranges
        else [],
        "text_random_mode": str(getattr(entry, "text_random_mode", "none") or "none"),
        "text_random_int_range": _normalize_random_int_range(int_range) if int_range else [],
        "option_fill_texts": entry.option_fill_texts,
        "fillable_option_indices": entry.fillable_option_indices,
        "attached_option_selects": list(attached) if attached else [],
        "is_location": getattr(entry, "is_location", False),
        "location_parts": list(loc_parts) if loc_parts else [],
        "dimension": _normalize_dimension_value(dim) if dim else None,
        "psycho_bias": str(getattr(entry, "psycho_bias", "custom") or "custom"),
    }


def deserialize_question_entry(data: dict[str, Any]) -> QuestionEntry:
    from surveycore.core.questions.config import QuestionEntry

    def _as_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except Exception:
            return default

    unknown_keys = set(data or {}) - _QUESTION_ENTRY_FIELDS
    if unknown_keys:
        logging.warning("忽略题目配置中的未知字段：%s", ", ".join(sorted(unknown_keys)))
    mode_raw = data.get("distribution_mode") or "random"
    probabilities = data.get("probabilities")
    custom_weights = data.get("custom_weights")
    option_fill_texts = data.get("option_fill_texts")
    validate_option_fill_texts(option_fill_texts)
    probabilities = resolve_prob_config(
        probabilities, custom_weights, prefer_custom=mode_raw == "custom"
    )
    if (
        mode_raw == "custom"
        and (custom_weights is None or custom_weights == [])
        and isinstance(probabilities, list)
    ):
        custom_weights = list(probabilities)
    entry = QuestionEntry(
        question_type=data.get("question_type") or "text",
        probabilities=probabilities,
        texts=data.get("texts"),
        rows=_as_int(data.get("rows"), 1),
        option_count=_as_int(data.get("option_count"), 0),
        distribution_mode=mode_raw,
        custom_weights=custom_weights,
        question_num=data.get("question_num"),
        question_title=data.get("question_title"),
        survey_provider=normalize_survey_provider(
            data.get("survey_provider"),
            default=SURVEY_PROVIDER_WJX,
        ),
        provider_question_id=str(data.get("provider_question_id") or "").strip() or None,
        provider_page_id=str(data.get("provider_page_id") or "").strip() or None,
        ai_enabled=bool(data.get("ai_enabled", False)),
        multi_text_blank_modes=_normalize_multi_text_blank_modes(
            data.get("multi_text_blank_modes")
        ),
        multi_text_blank_ai_flags=_normalize_multi_text_blank_ai_flags(
            data.get("multi_text_blank_ai_flags")
        ),
        multi_text_blank_int_ranges=_normalize_multi_text_blank_int_ranges(
            data.get("multi_text_blank_int_ranges")
        ),
        text_random_mode=str(data.get("text_random_mode") or "none"),
        text_random_int_range=_normalize_random_int_range(data.get("text_random_int_range")),
        option_fill_texts=option_fill_texts,
        fillable_option_indices=data.get("fillable_option_indices"),
        attached_option_selects=list(data.get("attached_option_selects") or []),
        is_location=bool(data.get("is_location")),
        location_parts=list(data.get("location_parts") or []),
        dimension=_normalize_dimension_value(data.get("dimension")),
        psycho_bias=_normalize_psycho_bias(data),
    )
    question_id = str(data.get("question_id") or "").strip()
    if question_id:
        setattr(entry, "question_id", question_id)
    return entry


_RUNTIME_CONFIG_SCALAR_FIELDS = tuple(
    field.name
    for field in fields(RuntimeConfig)
    if not field.name.startswith("_")
    and field.name
    not in {
        "question_entries",
        "questions_info",
        "answer_rules",
        "scheduled_prefill_rules",
        "dimension_groups",
        "random_ua_ratios",
        "weixin_random_ua_ratios",
    }
)


def _clone_plain(value: Any) -> Any:
    if value is None or type(value) in (int, float, str, bool):
        return value
    if type(value) is list:
        return [_clone_plain(item) for item in value]
    if type(value) is dict:
        return {k: _clone_plain(v) for k, v in value.items()}
    if type(value) is tuple:
        return tuple(_clone_plain(item) for item in value)
    return copy.deepcopy(value)


def _clone_question_entry(entry: Any) -> QuestionEntry:
    if type(entry) is not QuestionEntry and not isinstance(entry, QuestionEntry):
        return deserialize_question_entry(serialize_question_entry(entry))
    cloned = copy.copy(entry)
    mode_raw = entry.distribution_mode or "random"
    cloned.distribution_mode = mode_raw
    if mode_raw == "custom" and isinstance(entry.custom_weights, list) and entry.custom_weights:
        cw = _clone_plain(entry.custom_weights)
        cloned.custom_weights = cw
        cloned.probabilities = (
            list(cw) if all(type(x) in (int, float) for x in cw) else _clone_plain(cw)
        )
    else:
        probs = resolve_prob_config(
            entry.probabilities,
            entry.custom_weights,
            prefer_custom=mode_raw == "custom",
        )
        cloned.probabilities = _clone_plain(probs)
        cw = _clone_plain(entry.custom_weights)
        if (
            mode_raw == "custom"
            and (cw is None or cw == [])
            and isinstance(cloned.probabilities, list)
        ):
            cw = list(cloned.probabilities)
        cloned.custom_weights = cw
    if isinstance(entry.texts, list):
        cloned.texts = list(entry.texts)
    if entry.multi_text_blank_modes:
        cloned.multi_text_blank_modes = list(entry.multi_text_blank_modes)
    if entry.multi_text_blank_ai_flags:
        cloned.multi_text_blank_ai_flags = list(entry.multi_text_blank_ai_flags)
    if entry.multi_text_blank_int_ranges:
        cloned.multi_text_blank_int_ranges = [list(r) for r in entry.multi_text_blank_int_ranges]
    if entry.text_random_int_range:
        cloned.text_random_int_range = list(entry.text_random_int_range)
    if entry.option_fill_texts is not None:
        cloned.option_fill_texts = _clone_plain(entry.option_fill_texts)
    if isinstance(entry.fillable_option_indices, list):
        cloned.fillable_option_indices = list(entry.fillable_option_indices)
    if entry.attached_option_selects:
        cloned.attached_option_selects = _clone_plain(entry.attached_option_selects)
    if entry.location_parts:
        cloned.location_parts = list(entry.location_parts)
    if not entry.survey_provider:
        cloned.survey_provider = SURVEY_PROVIDER_WJX
    return cloned


def _clone_survey_question_meta(
    item: SurveyQuestionMeta,
    *,
    default_provider: str = SURVEY_PROVIDER_WJX,
) -> SurveyQuestionMeta:
    cloned = copy.copy(item)
    if item.row_texts:
        cloned.row_texts = list(item.row_texts)
    if item.option_texts:
        cloned.option_texts = list(item.option_texts)
    if item.forced_texts:
        cloned.forced_texts = list(item.forced_texts)
    if item.fillable_options:
        cloned.fillable_options = list(item.fillable_options)
    if item.attached_option_selects:
        cloned.attached_option_selects = _clone_plain(item.attached_option_selects)
    if item.text_input_labels:
        cloned.text_input_labels = list(item.text_input_labels)
    if item.jump_rules:
        cloned.jump_rules = _clone_plain(item.jump_rules)
    if item.display_conditions:
        cloned.display_conditions = _clone_plain(item.display_conditions)
    if item.controls_display_targets:
        cloned.controls_display_targets = _clone_plain(item.controls_display_targets)
    if item.question_media:
        cloned.question_media = _clone_plain(item.question_media)
    if item.provider_page_raw is not None:
        cloned.provider_page_raw = _clone_plain(item.provider_page_raw)
    if not item.provider:
        cloned.provider = normalize_survey_provider(item.provider, default=default_provider)
    if not item.provider_page_id:
        cloned.provider_page_id = str(int(item.page or 1))
    return cloned


def _fast_serialize_question_meta(question: SurveyQuestionMeta) -> dict[str, Any]:
    return {
        "num": int(question.num),
        "title": question.title.strip()
        if isinstance(question.title, str)
        else str(question.title or "").strip(),
        "display_num": question.display_num,
        "description": question.description.strip()
        if isinstance(question.description, str)
        else str(question.description or "").strip(),
        "type_code": question.type_code or "0",
        "options": int(question.options or 0),
        "rows": int(question.rows or 1),
        "row_texts": list(question.row_texts) if question.row_texts else [],
        "page": int(question.page or 1),
        "option_texts": list(question.option_texts) if question.option_texts else [],
        "forced_option_index": question.forced_option_index,
        "forced_option_text": str(question.forced_option_text or "").strip(),
        "forced_texts": list(question.forced_texts) if question.forced_texts else [],
        "fillable_options": list(question.fillable_options) if question.fillable_options else [],
        "attached_option_selects": _clone_plain(question.attached_option_selects)
        if question.attached_option_selects
        else [],
        "has_attached_option_select": bool(question.has_attached_option_select),
        "is_location": bool(question.is_location),
        "is_rating": bool(question.is_rating),
        "is_description": bool(question.is_description),
        "rating_max": int(question.rating_max or 0),
        "text_inputs": int(question.text_inputs or 0),
        "text_input_labels": list(question.text_input_labels) if question.text_input_labels else [],
        "is_multi_text": bool(question.is_multi_text),
        "is_text_like": bool(question.is_text_like),
        "is_slider_matrix": bool(question.is_slider_matrix),
        "has_jump": bool(question.has_jump),
        "jump_rules": _clone_plain(question.jump_rules) if question.jump_rules else [],
        "has_display_condition": bool(question.has_display_condition),
        "display_conditions": _clone_plain(question.display_conditions)
        if question.display_conditions
        else [],
        "has_dependent_display_logic": bool(question.has_dependent_display_logic),
        "controls_display_targets": _clone_plain(question.controls_display_targets)
        if question.controls_display_targets
        else [],
        "logic_parse_status": question.logic_parse_status or "unknown",
        "question_media": _clone_plain(question.question_media) if question.question_media else [],
        "slider_min": question.slider_min,
        "slider_max": question.slider_max,
        "slider_step": question.slider_step,
        "multi_min_limit": question.multi_min_limit,
        "multi_max_limit": question.multi_max_limit,
        "provider": question.provider or SURVEY_PROVIDER_WJX,
        "provider_question_id": str(question.provider_question_id or "").strip(),
        "provider_page_id": str(question.provider_page_id or "").strip(),
        "provider_type": str(question.provider_type or "").strip(),
        "provider_page_raw": question.provider_page_raw,
        "unsupported": bool(question.unsupported),
        "unsupported_reason": str(question.unsupported_reason or "").strip(),
        "required": bool(question.required),
        "question_id": str(getattr(question, "question_id", "") or ""),
    }


def clone_question_entries(entries: Any) -> list[Any]:
    if not entries:
        return []
    cloned: list[Any] = []
    for item in entries:
        try:
            cloned.append(_clone_question_entry(item))
        except Exception as exc:
            logging.info("跳过无法复制的题目配置: %s", exc)
    return cloned


def clone_questions_info(
    questions: Any, *, default_provider: str = SURVEY_PROVIDER_WJX
) -> list[SurveyQuestionMeta]:
    if not questions:
        return []
    source = list(questions)
    if all(isinstance(item, SurveyQuestionMeta) for item in source):
        return [
            _clone_survey_question_meta(item, default_provider=default_provider) for item in source
        ]
    cloned = clone_survey_question_metas(source, default_provider=default_provider)
    for source_item, cloned_item in zip(source, cloned, strict=False):
        stable_id = str(getattr(source_item, "question_id", "") or "").strip()
        if stable_id:
            setattr(cloned_item, "question_id", stable_id)
    return cloned


def build_runtime_config_snapshot(
    config: RuntimeConfig,
    *,
    question_entries: Any = None,
    questions_info: Any = None,
) -> RuntimeConfig:
    snapshot = copy.copy(config)
    default_provider = normalize_survey_provider(
        getattr(snapshot, "survey_provider", None),
        default=detect_survey_provider(getattr(snapshot, "url", "")),
    )
    snapshot.survey_provider = default_provider
    entry_source = (
        question_entries
        if question_entries is not None
        else getattr(config, "question_entries", [])
    )
    info_source = (
        questions_info if questions_info is not None else getattr(config, "questions_info", [])
    )
    snapshot.question_entries = clone_question_entries(entry_source)
    snapshot.questions_info = clone_questions_info(info_source, default_provider=default_provider)
    snapshot.answer_rules = _clone_plain(config.answer_rules) if config.answer_rules else []
    snapshot.scheduled_prefill_rules = (
        _clone_plain(config.scheduled_prefill_rules) if config.scheduled_prefill_rules else []
    )
    snapshot.dimension_groups = list(config.dimension_groups) if config.dimension_groups else []
    snapshot.random_ua_ratios = dict(config.random_ua_ratios) if config.random_ua_ratios else {}
    snapshot.weixin_random_ua_ratios = dict(config.weixin_random_ua_ratios)
    return snapshot


def normalize_runtime_config_payload(raw: dict[str, Any]) -> RuntimeConfig:

    def _as_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except Exception:
            return default

    def _as_bool(value: Any, default: bool = False) -> bool:
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            text = value.strip().lower()
            if text in {"1", "true", "yes", "on"}:
                return True
            if text in {"0", "false", "no", "off", ""}:
                return False
            return default
        return bool(value)

    def _tuple_pair(value: Any) -> tuple[int, int]:
        try:
            if isinstance(value, (list, tuple)) and len(value) >= 2:
                return int(value[0]), int(value[1])
        except Exception as exc:
            log_suppressed_exception("_tuple_pair failure", exc, level=logging.WARNING)
        return 0, 0

    def _reverse_fill_format(value: Any) -> str:
        normalized = str(value or REVERSE_FILL_FORMAT_AUTO).strip().lower()
        return normalized if normalized in _REVERSE_FILL_FORMATS else REVERSE_FILL_FORMAT_AUTO

    source_version = _as_int(raw.get("schema_version"), 1)
    if source_version > CONFIG_SCHEMA_VERSION:
        raise ValueError(f"不支持的配置版本：{source_version}")
    config = RuntimeConfig()
    config.schema_version = CONFIG_SCHEMA_VERSION
    unknown_keys = set(raw or {}) - _RUNTIME_CONFIG_FIELDS
    if unknown_keys and not set(raw or {}).issubset(_LEGACY_CONFIG_ROOT_FIELDS):
        logging.warning("忽略配置中的未知字段：%s", ", ".join(sorted(unknown_keys)))
    config.url = str(raw.get("url") or "")
    config.survey_title = str(raw.get("survey_title") or "")
    config.survey_provider = normalize_survey_provider(
        raw.get("survey_provider"),
        default=detect_survey_provider(config.url),
    )
    allow_weixin = raw.get("allow_weixin")
    if allow_weixin is not None and not isinstance(allow_weixin, bool):
        raise ValueError("allow_weixin 必须为布尔值或空值")
    config.allow_weixin = allow_weixin
    config.target = _as_int(raw.get("target"), 1)
    config.threads = _as_int(raw.get("threads"), 1)
    config.submit_interval = _tuple_pair(raw.get("submit_interval"))
    config.answer_duration = _normalize_answer_duration_range(raw.get("answer_duration"))
    config.answer_datetime_window = normalize_answer_datetime_window(
        raw.get("answer_datetime_window")
    )
    custom_proxy_api = str(raw.get("custom_proxy_api") or "").strip()
    proxy_source = str(raw.get("proxy_source") or "default").strip().lower()
    if proxy_source not in ("default", "benefit", "custom"):
        proxy_source = "default"
    config.proxy_source = proxy_source
    config.custom_proxy_api = custom_proxy_api
    config.random_ip_enabled = _as_bool(raw.get("random_ip_enabled"), False)
    raw_area_code = raw.get("proxy_area_code")
    config.proxy_area_code = None if raw_area_code is None else str(raw_area_code)
    config.random_ua_enabled = _as_bool(raw.get("random_ua_enabled"), False)
    config.weixin_random_ua_enabled = _as_bool(raw.get("weixin_random_ua_enabled"), True)
    config.random_ua_ratios = _normalize_user_agent_ratios(raw.get("random_ua_ratios"))
    config.weixin_random_ua_ratios = _normalize_user_agent_ratios(
        raw.get("weixin_random_ua_ratios"), default=config.weixin_random_ua_ratios
    )

    config.fail_stop_enabled = bool(raw.get("fail_stop_enabled", True))
    config.pause_on_aliyun_captcha = bool(raw.get("pause_on_aliyun_captcha", True))
    config.reliability_mode_enabled = bool(raw.get("reliability_mode_enabled", True))
    config.psycho_target_alpha = normalize_target_alpha(raw.get("psycho_target_alpha"))
    config.reverse_fill_enabled = _as_bool(raw.get("reverse_fill_enabled", False), False)
    config.reverse_fill_source_path = str(raw.get("reverse_fill_source_path") or "")
    config.reverse_fill_format = _reverse_fill_format(raw.get("reverse_fill_format"))
    config.reverse_fill_start_row = max(1, _as_int(raw.get("reverse_fill_start_row"), 1))
    config.reverse_fill_threads = max(
        1, _as_int(raw.get("reverse_fill_threads"), config.threads or 1)
    )
    config.answer_rules = []
    config.scheduled_prefill_rules = []
    config.scheduled_wait_manual_completion = _as_bool(
        raw.get("scheduled_wait_manual_completion", True), True
    )
    raw_prefill = raw.get("scheduled_prefill_rules")
    if isinstance(raw_prefill, list):
        for item in raw_prefill:
            if not isinstance(item, dict):
                continue
            keyword = str(item.get("keyword") or "").strip()
            answer = str(item.get("answer") or "").strip()
            if keyword or answer:
                config.scheduled_prefill_rules.append({"keyword": keyword, "answer": answer})
    config.dimension_groups = _normalize_dimension_groups(raw.get("dimension_groups"))
    raw_rules = raw.get("answer_rules")
    if isinstance(raw_rules, list):
        for item in raw_rules:
            normalized_rule = normalize_rule_dict(item)
            if normalized_rule:
                config.answer_rules.append(normalized_rule)

    ai_keys = {
        "ai_mode",
        "ai_provider",
        "ai_api_key",
        "ai_base_url",
        "ai_api_protocol",
        "ai_model",
        "ai_system_prompt",
    }
    has_ai_keys = any(key in raw for key in ai_keys)
    config.ai_config_mode = str(
        raw.get("ai_config_mode") or ("override" if has_ai_keys else "inherit")
    )
    if config.ai_config_mode not in {"inherit", "override"}:
        config.ai_config_mode = "inherit"
    if has_ai_keys:
        config.ai_mode = "provider"
        config.ai_provider = "custom"
        config.ai_api_key = str(raw.get("ai_api_key") or "")
        config.ai_base_url = str(raw.get("ai_base_url") or "")
        config.ai_api_protocol = str(raw.get("ai_api_protocol") or "auto")
        config.ai_model = str(raw.get("ai_model") or "")
        config.ai_system_prompt = str(raw.get("ai_system_prompt") or "")

    entries_data = raw.get("question_entries") or []
    config.question_entries = []
    for item in entries_data:
        entry = deserialize_question_entry(item)
        if (
            config.survey_provider != SURVEY_PROVIDER_WJX
            and getattr(entry, "provider_question_id", None)
            and normalize_survey_provider(getattr(entry, "survey_provider", None))
            == SURVEY_PROVIDER_WJX
        ):
            entry.survey_provider = config.survey_provider
        config.question_entries.append(entry)

    questions_info_data = raw.get("questions_info") or []
    if isinstance(questions_info_data, list):
        for item in questions_info_data:
            if isinstance(item, dict):
                unknown_question_keys = set(item) - _SURVEY_QUESTION_META_FIELDS
                if unknown_question_keys:
                    logging.warning(
                        "忽略题目元数据中的未知字段：%s",
                        ", ".join(sorted(unknown_question_keys)),
                    )
        normalized_questions = ensure_questions_provider_fields(
            questions_info_data,
            default_provider=config.survey_provider,
        )
        config.questions_info = ensure_survey_question_metas(
            normalized_questions,
            default_provider=config.survey_provider,
        )
        for raw_item, question in zip(questions_info_data, config.questions_info, strict=False):
            if isinstance(raw_item, dict):
                stable_id = str(raw_item.get("question_id") or "").strip()
                if stable_id:
                    setattr(question, "question_id", stable_id)
    else:
        config.questions_info = []
    config.answer_rules, _ = sanitize_answer_rules(config.answer_rules, config.questions_info or [])
    return config


def serialize_runtime_config(
    config: RuntimeConfig,
    *,
    include_secrets: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        name: getattr(config, name) for name in _RUNTIME_CONFIG_SCALAR_FIELDS
    }
    payload["answer_rules"] = _clone_plain(config.answer_rules) if config.answer_rules else []
    payload["scheduled_prefill_rules"] = (
        _clone_plain(config.scheduled_prefill_rules) if config.scheduled_prefill_rules else []
    )
    payload["dimension_groups"] = list(config.dimension_groups) if config.dimension_groups else []
    payload["random_ua_ratios"] = dict(config.random_ua_ratios) if config.random_ua_ratios else {}
    payload["weixin_random_ua_ratios"] = dict(config.weixin_random_ua_ratios)
    payload["ai_mode"] = "provider"
    payload["schema_version"] = CONFIG_SCHEMA_VERSION
    payload["question_entries"] = [
        serialize_question_entry(entry) for entry in (config.question_entries or [])
    ]
    questions_info = config.questions_info or []
    if all(isinstance(q, SurveyQuestionMeta) for q in questions_info):
        payload["questions_info"] = [_fast_serialize_question_meta(q) for q in questions_info]
    else:
        payload["questions_info"] = serialize_survey_question_metas(questions_info)
        for question_payload, question in zip(
            payload["questions_info"], questions_info, strict=False
        ):
            question_payload["question_id"] = str(getattr(question, "question_id", "") or "")
    if not include_secrets:
        payload.pop("ai_api_key", None)
    return payload


def deserialize_runtime_config(payload: dict[str, Any]) -> RuntimeConfig:
    return normalize_runtime_config_payload(payload)
