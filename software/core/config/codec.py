from __future__ import annotations

import copy
import logging
from collections.abc import Iterable, Mapping, MutableMapping
from dataclasses import fields
from typing import overload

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
from surveycore.models import OptionFillText
from surveycore.providers.contracts import (
    SurveyQuestionMeta,
    clone_survey_question_metas,
    ensure_survey_question_metas,
    serialize_survey_question_metas,
)

from software.core.config.answer_datetime_window import normalize_answer_datetime_window
from software.core.config.proxy_address import safe_proxy_address
from software.core.config.schema import CONFIG_SCHEMA_VERSION, RuntimeConfig
from software.core.config.user_agents import UserAgentRandomSource, select_user_agent_from_ratios
from software.logging.log_utils import log_suppressed_exception
from software.providers.common import (
    SURVEY_PROVIDER_WJX,
    detect_survey_provider,
    ensure_questions_provider_fields,
    normalize_survey_provider,
)

_TEXT_RANDOM_MODES = frozenset({"none", "name", "mobile", "id_card", "integer"})
_REVERSE_FILL_FORMATS = frozenset(
    {
        REVERSE_FILL_FORMAT_AUTO,
        REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        REVERSE_FILL_FORMAT_WJX_SCORE,
        REVERSE_FILL_FORMAT_WJX_TEXT,
    }
)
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
    "set_question_id",
]

_QUESTION_ENTRY_FIELDS = {f.name for f in fields(QuestionEntry)} | {"question_id"}
_SURVEY_QUESTION_META_FIELDS = {f.name for f in fields(SurveyQuestionMeta)} | {"question_id"}
_RUNTIME_CONTAINER_FIELDS = frozenset(
    [
        "question_entries",
        "questions_info",
        "answer_rules",
        "scheduled_prefill_rules",
        "dimension_groups",
        "random_ua_ratios",
        "weixin_random_ua_ratios",
    ]
)
_RUNTIME_CONFIG_FIELDS = {f.name for f in fields(RuntimeConfig) if not f.name.startswith("_")} | {
    "question_entries",
    "questions_info",
}
_RUNTIME_CONFIG_SCALAR_FIELDS = tuple(
    f.name
    for f in fields(RuntimeConfig)
    if not f.name.startswith("_") and f.name not in _RUNTIME_CONTAINER_FIELDS
)
_LEGACY_CONFIG_ROOT_FIELDS = frozenset(
    ["answers", "execution", "network", "psychometrics", "reverseFill", "schemaVersion", "survey"]
)
_AI_SETTING_KEYS = tuple(
    [
        "ai_mode",
        "ai_provider",
        "ai_api_key",
        "ai_base_url",
        "ai_api_protocol",
        "ai_model",
        "ai_system_prompt",
    ]
)
_BOOL_CONFIG_SPECS: tuple[tuple[str, bool], ...] = (
    ("random_ip_enabled", False),
    ("random_ua_enabled", False),
    ("weixin_random_ua_enabled", True),
    ("fail_stop_enabled", True),
    ("pause_on_aliyun_captcha", True),
    ("reliability_mode_enabled", True),
    ("reverse_fill_enabled", False),
    ("scheduled_ai_review_enabled", False),
)
_META_INT_DEFAULTS = (
    ("options", 0),
    ("rows", 1),
    ("page", 1),
    ("rating_max", 0),
    ("text_inputs", 0),
)
_META_BOOL_FIELDS = tuple(
    [
        "has_attached_option_select",
        "is_location",
        "is_rating",
        "is_description",
        "is_multi_text",
        "is_text_like",
        "is_slider_matrix",
        "has_jump",
        "has_display_condition",
        "has_dependent_display_logic",
        "unsupported",
        "required",
    ]
)
_META_STRIP_STR_FIELDS = tuple(
    [
        "title",
        "description",
        "forced_option_text",
        "provider_question_id",
        "provider_page_id",
        "provider_type",
        "unsupported_reason",
    ]
)
_META_LIST_FIELDS = tuple(
    ["row_texts", "option_texts", "forced_texts", "fillable_options", "text_input_labels"]
)
_META_CLONE_LIST_FIELDS = tuple(
    [
        "attached_option_selects",
        "jump_rules",
        "display_conditions",
        "controls_display_targets",
        "question_media",
    ]
)
_META_DIRECT_FIELDS = tuple(
    [
        "display_num",
        "forced_option_index",
        "slider_min",
        "slider_max",
        "slider_step",
        "multi_min_limit",
        "multi_max_limit",
        "provider_page_raw",
    ]
)
_ENTRY_DIRECT_FIELDS = tuple(
    [
        "question_type",
        "texts",
        "rows",
        "option_count",
        "custom_weights",
        "question_num",
        "option_fill_texts",
        "fillable_option_indices",
    ]
)


def set_question_id(question: object, stable_id: str) -> None:
    if isinstance(question, MutableMapping):
        question["question_id"] = stable_id
    else:
        object.__setattr__(question, "question_id", stable_id)


def _coerce_int(value: object, default: int = 0) -> int:
    try:
        if not isinstance(value, (str, int, float, bytes)):
            return default
        return int(value)
    except TypeError, ValueError, OverflowError:
        return default


def _normalize_user_agent_ratios(
    raw_ratios: object, *, default: dict[str, int] = _DEFAULT_RANDOM_UA_RATIOS
) -> dict[str, int]:
    if not isinstance(raw_ratios, dict):
        return dict(default)
    ratios = {k: _coerce_int(raw_ratios.get(k), 0) for k in _DEFAULT_RANDOM_UA_RATIOS}
    if any(v < 0 or v > 100 for v in ratios.values()) or sum(ratios.values()) != 100:
        return dict(default)
    return ratios


def _select_user_agent_from_ratios(
    ratios: dict[str, int], *, rng: UserAgentRandomSource | None = None
) -> UserAgentProfile | None:
    return select_user_agent_from_ratios(ratios, rng=rng)


def _normalize_multi_text_blank_modes(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [
        m if (m := str(item or "none").strip().lower()) in _TEXT_RANDOM_MODES else "none"
        for item in raw
    ]


def _normalize_multi_text_blank_ai_flags(raw: object) -> list[bool]:
    return [normalize_bool(item) for item in raw] if isinstance(raw, list) else []


def _normalize_random_int_range(raw: object) -> list[int]:
    return [] if raw in (None, "", []) else serialize_random_int_range(raw)


def _normalize_multi_text_blank_int_ranges(raw: object) -> list[list[int]]:
    return [_normalize_random_int_range(item) for item in raw] if isinstance(raw, list) else []


def _legacy_answer_duration_to_range(value: int) -> tuple[int, int]:
    normalized = min(MAX_ANSWER_DURATION_SECONDS, max(0, int(value or 0)))
    if normalized <= 0:
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
    low = max(0, round(normalized * 0.9))
    return low, min(MAX_ANSWER_DURATION_SECONDS, max(low, round(normalized * 1.1)))


def normalize_answer_duration_range(value: object) -> tuple[int, int]:
    if value in (None, "", []):
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
    try:
        if isinstance(value, (list, tuple)):
            if len(value) >= 2:
                if not all(isinstance(part, (str, int, float, bytes)) for part in value[:2]):
                    return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
                low = min(MAX_ANSWER_DURATION_SECONDS, max(0, int(value[0])))
                high = min(MAX_ANSWER_DURATION_SECONDS, max(low, int(value[1])))
                if low == 0 and high == 0:
                    return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
                return _legacy_answer_duration_to_range(low) if low == high else (low, high)
            return (
                _legacy_answer_duration_to_range(int(value[0]))
                if len(value) == 1
                else DEFAULT_ANSWER_DURATION_RANGE_SECONDS
            )
        if isinstance(value, (str, int, float, bytes)):
            return _legacy_answer_duration_to_range(int(value))
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS
    except (TypeError, ValueError, OverflowError) as exc:
        log_suppressed_exception(
            "normalize_answer_duration_range failure", exc, level=logging.WARNING
        )
        return DEFAULT_ANSWER_DURATION_RANGE_SECONDS


def _normalize_dimension_value(raw: object) -> str | None:
    try:
        text = str(raw or "").strip()
    except Exception:
        text = ""
    return None if (not text or text == "未分组") else text


def _normalize_dimension_groups(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(n for item in raw if (n := _normalize_dimension_value(item))))


def _resolve_entry_probabilities(
    probabilities: object, custom_weights: object, mode: str | None
) -> object:
    if mode == "custom" and isinstance(custom_weights, list) and custom_weights:
        return custom_weights
    return resolve_prob_config(probabilities, custom_weights, prefer_custom=mode == "custom")


def serialize_question_entry(entry: QuestionEntry) -> dict[str, object]:
    mode = getattr(entry, "distribution_mode", None)
    raw_provider = getattr(entry, "survey_provider", None)
    out: dict[str, object] = {name: getattr(entry, name) for name in _ENTRY_DIRECT_FIELDS}
    out.update(
        {
            "probabilities": _resolve_entry_probabilities(
                entry.probabilities, entry.custom_weights, mode
            ),
            "distribution_mode": mode,
            "question_title": getattr(entry, "question_title", None),
            "survey_provider": raw_provider
            if raw_provider in ("wjx", "qq", "credamo")
            else normalize_survey_provider(raw_provider),
            "provider_question_id": str(getattr(entry, "provider_question_id", None) or ""),
            "provider_page_id": str(getattr(entry, "provider_page_id", None) or ""),
            "question_id": str(getattr(entry, "question_id", None) or ""),
            "ai_enabled": bool(getattr(entry, "ai_enabled", False)),
            "multi_text_blank_modes": _normalize_multi_text_blank_modes(
                getattr(entry, "multi_text_blank_modes", None)
            ),
            "multi_text_blank_ai_flags": _normalize_multi_text_blank_ai_flags(
                getattr(entry, "multi_text_blank_ai_flags", None)
            ),
            "multi_text_blank_int_ranges": _normalize_multi_text_blank_int_ranges(
                getattr(entry, "multi_text_blank_int_ranges", None)
            ),
            "text_random_mode": str(getattr(entry, "text_random_mode", "none") or "none"),
            "text_random_int_range": _normalize_random_int_range(
                getattr(entry, "text_random_int_range", None)
            ),
            "attached_option_selects": list(getattr(entry, "attached_option_selects", None) or ()),
            "is_location": getattr(entry, "is_location", False),
            "location_parts": list(getattr(entry, "location_parts", None) or ()),
            "dimension": _normalize_dimension_value(getattr(entry, "dimension", None)),
            "psycho_bias": str(getattr(entry, "psycho_bias", "custom") or "custom"),
        }
    )
    return out


def deserialize_question_entry(data: dict[str, object]) -> QuestionEntry:
    if unknown_keys := set(data or {}) - _QUESTION_ENTRY_FIELDS:
        logging.warning("忽略题目配置中的未知字段：%s", ", ".join(sorted(unknown_keys)))
    mode_value = data.get("distribution_mode")
    mode_raw = mode_value if isinstance(mode_value, str) else "random"
    custom_weights = data.get("custom_weights")
    raw_option_fill_texts = data.get("option_fill_texts")
    option_fill_texts: list[OptionFillText] | None = (
        raw_option_fill_texts
        if isinstance(raw_option_fill_texts, list)
        and all(item is None or isinstance(item, (str, list)) for item in raw_option_fill_texts)
        else None
    )
    validate_option_fill_texts(option_fill_texts)
    probability_input = data.get("probabilities")
    probability_input = probability_input if isinstance(probability_input, (int, list)) else None
    custom_weights = custom_weights if isinstance(custom_weights, (list, type(None))) else None
    if isinstance(probability_input, list):
        if all(isinstance(item, (int, float)) for item in probability_input):
            probability_input = [float(item) for item in probability_input]
        elif all(
            isinstance(item, list) and all(isinstance(part, (int, float)) for part in item)
            for item in probability_input
        ):
            probability_input = [[float(part) for part in item] for item in probability_input]
        else:
            probability_input = None
    if isinstance(custom_weights, list):
        if all(isinstance(item, (int, float)) for item in custom_weights):
            custom_weights = [float(item) for item in custom_weights]
        elif all(
            isinstance(item, list) and all(isinstance(part, (int, float)) for part in item)
            for item in custom_weights
        ):
            custom_weights = [[float(part) for part in item] for item in custom_weights]
        elif not all(isinstance(item, (int, float, str)) for item in custom_weights):
            custom_weights = None
    probabilities = resolve_prob_config(
        probability_input, custom_weights, prefer_custom=mode_raw == "custom"
    )
    if (
        mode_raw == "custom"
        and (custom_weights is None or custom_weights == [])
        and isinstance(probabilities, list)
    ):
        custom_weights = list(probabilities)
    bias = str(data.get("psycho_bias") or "custom")
    question_type = data.get("question_type")
    question_num = data.get("question_num")
    question_title = data.get("question_title")
    texts = data.get("texts")
    fillable_option_indices = data.get("fillable_option_indices")
    attached_option_selects = data.get("attached_option_selects")
    location_parts = data.get("location_parts")
    entry = QuestionEntry(
        question_type=(question_type if isinstance(question_type, str) else "text"),
        probabilities=probabilities,
        texts=[item for item in texts if isinstance(item, str)]
        if isinstance(texts, list)
        else None,
        rows=_coerce_int(data.get("rows"), 1),
        option_count=_coerce_int(data.get("option_count"), 0),
        distribution_mode=mode_raw,
        custom_weights=custom_weights if isinstance(custom_weights, list) else None,
        question_num=question_num if isinstance(question_num, int) else None,
        question_title=question_title if isinstance(question_title, str) else None,
        survey_provider=normalize_survey_provider(
            data.get("survey_provider"), default=SURVEY_PROVIDER_WJX
        ),
        provider_question_id=str(data.get("provider_question_id") or "").strip() or None,
        provider_page_id=str(data.get("provider_page_id") or "").strip() or None,
        ai_enabled=normalize_bool(data.get("ai_enabled", False)),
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
        option_fill_texts=option_fill_texts if isinstance(option_fill_texts, list) else None,
        fillable_option_indices=[item for item in fillable_option_indices if isinstance(item, int)]
        if isinstance(fillable_option_indices, list)
        else None,
        attached_option_selects=[item for item in attached_option_selects if isinstance(item, dict)]
        if isinstance(attached_option_selects, list)
        else [],
        is_location=normalize_bool(data.get("is_location")),
        location_parts=[item for item in location_parts if isinstance(item, str)]
        if isinstance(location_parts, list)
        else [],
        dimension=_normalize_dimension_value(data.get("dimension")),
        psycho_bias=bias if bias in ("left", "center", "right") else "custom",
    )
    if question_id := str(data.get("question_id") or "").strip():
        set_question_id(entry, question_id)
    return entry


@overload
def _clone_plain[K, V](value: dict[K, V]) -> dict[K, V]: ...


@overload
def _clone_plain(value: object) -> object: ...


def _clone_plain(value: object) -> object:
    if value is None or type(value) in (int, float, str, bool):
        return value
    if type(value) is list:
        return [_clone_plain(item) for item in value]
    if type(value) is dict:
        return {k: _clone_plain(v) for k, v in value.items()}
    if type(value) is tuple:
        return tuple(_clone_plain(item) for item in value)
    return copy.deepcopy(value)


def _clone_question_entry(entry: QuestionEntry) -> QuestionEntry:
    if not isinstance(entry, QuestionEntry):
        return deserialize_question_entry(serialize_question_entry(entry))
    cloned = copy.deepcopy(entry)
    mode_raw = entry.distribution_mode or "random"
    cloned.distribution_mode = mode_raw
    probabilities = _resolve_entry_probabilities(
        entry.probabilities, entry.custom_weights, mode_raw
    )
    if isinstance(probabilities, list):
        cloned.probabilities = copy.deepcopy(probabilities)
    elif isinstance(probabilities, int) or probabilities is None:
        cloned.probabilities = probabilities
    if (
        mode_raw == "custom"
        and (cloned.custom_weights is None or cloned.custom_weights == [])
        and isinstance(cloned.probabilities, list)
    ):
        cloned.custom_weights = copy.deepcopy(cloned.probabilities)
    if not entry.survey_provider:
        cloned.survey_provider = SURVEY_PROVIDER_WJX
    return cloned


def _clone_survey_question_meta(
    item: SurveyQuestionMeta, *, default_provider: str = SURVEY_PROVIDER_WJX
) -> SurveyQuestionMeta:
    cloned = copy.deepcopy(item)
    if not item.provider:
        cloned.provider = normalize_survey_provider(item.provider, default=default_provider)
    if not item.provider_page_id:
        cloned.provider_page_id = str(int(item.page or 1))
    return cloned


def _fast_serialize_question_meta(question: SurveyQuestionMeta) -> dict[str, object]:
    out: dict[str, object] = {
        "num": int(question.num),
        "type_code": question.type_code or "0",
        "logic_parse_status": question.logic_parse_status or "unknown",
        "provider": question.provider or SURVEY_PROVIDER_WJX,
        "question_id": str(getattr(question, "question_id", "") or ""),
    }
    for name, default in _META_INT_DEFAULTS:
        out[name] = int(getattr(question, name) or default)
    for name in _META_BOOL_FIELDS:
        out[name] = bool(getattr(question, name))
    for name in _META_STRIP_STR_FIELDS:
        val = getattr(question, name)
        out[name] = val.strip() if isinstance(val, str) else str(val or "").strip()
    for name in _META_LIST_FIELDS:
        out[name] = list(val) if (val := getattr(question, name)) else []
    for name in _META_CLONE_LIST_FIELDS:
        out[name] = _clone_plain(val) if (val := getattr(question, name)) else []
    for name in _META_DIRECT_FIELDS:
        out[name] = getattr(question, name)
    return out


def clone_question_entries(entries: Iterable[QuestionEntry] | None) -> list[QuestionEntry]:
    if not entries:
        return []
    cloned: list[QuestionEntry] = []
    for item in entries:
        try:
            cloned.append(_clone_question_entry(item))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError(f"第{len(cloned) + 1}项题目配置无法复制") from exc
    return cloned


def clone_questions_info(
    questions: Iterable[SurveyQuestionMeta | Mapping[str, object]] | None,
    *,
    default_provider: str = SURVEY_PROVIDER_WJX,
) -> list[SurveyQuestionMeta]:
    if not questions:
        return []
    source = list(questions)
    if all(isinstance(item, SurveyQuestionMeta) for item in source):
        return [
            _clone_survey_question_meta(item, default_provider=default_provider)
            for item in source
            if isinstance(item, SurveyQuestionMeta)
        ]
    cloned = clone_survey_question_metas(source, default_provider=default_provider)
    for source_item, cloned_item in zip(source, cloned, strict=False):
        if stable_id := str(getattr(source_item, "question_id", "") or "").strip():
            set_question_id(cloned_item, stable_id)
    return cloned


def _clone_runtime_containers(config: RuntimeConfig) -> dict[str, object]:
    return {
        "answer_rules": _clone_plain(config.answer_rules) if config.answer_rules else [],
        "scheduled_prefill_rules": _clone_plain(config.scheduled_prefill_rules)
        if config.scheduled_prefill_rules
        else [],
        "dimension_groups": list(config.dimension_groups) if config.dimension_groups else [],
        "random_ua_ratios": dict(config.random_ua_ratios) if config.random_ua_ratios else {},
        "weixin_random_ua_ratios": dict(config.weixin_random_ua_ratios),
    }


def build_runtime_config_snapshot(
    config: RuntimeConfig,
    *,
    question_entries: Iterable[QuestionEntry] | None = None,
    questions_info: Iterable[SurveyQuestionMeta | Mapping[str, object]] | None = None,
) -> RuntimeConfig:
    snapshot = copy.copy(config)
    snapshot.custom_proxy_api = safe_proxy_address(snapshot.custom_proxy_api)
    default_provider = normalize_survey_provider(
        getattr(snapshot, "survey_provider", None),
        default=detect_survey_provider(getattr(snapshot, "url", "")),
    )
    snapshot.survey_provider = default_provider
    snapshot.question_entries = clone_question_entries(
        question_entries
        if question_entries is not None
        else getattr(config, "question_entries", [])
    )
    snapshot.questions_info = clone_questions_info(
        questions_info if questions_info is not None else getattr(config, "questions_info", []),
        default_provider=default_provider,
    )
    for name, value in _clone_runtime_containers(config).items():
        setattr(snapshot, name, value)
    return snapshot


def normalize_bool(value: object, default: bool = False) -> bool:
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


def normalize_submit_interval(value: object) -> tuple[int, int]:
    try:
        if isinstance(value, (list, tuple)) and value:
            low = max(0, int(value[0]))
            return low, max(low, int(value[1])) if len(value) > 1 else low
    except (TypeError, ValueError, OverflowError) as exc:
        log_suppressed_exception("normalize_submit_interval failure", exc, level=logging.WARNING)
    return 0, 0


def normalize_runtime_config_payload(raw: dict[str, object]) -> RuntimeConfig:
    source_version = _coerce_int(raw.get("schema_version"), 1)
    if source_version > CONFIG_SCHEMA_VERSION:
        raise ValueError(f"不支持的配置版本：{source_version}")
    config = RuntimeConfig()
    config.schema_version = CONFIG_SCHEMA_VERSION
    if (unknown_keys := set(raw or {}) - _RUNTIME_CONFIG_FIELDS) and not set(raw or {}).issubset(
        _LEGACY_CONFIG_ROOT_FIELDS
    ):
        logging.warning("忽略配置中的未知字段：%s", ", ".join(sorted(unknown_keys)))
    for name in ("url", "survey_title", "reverse_fill_source_path"):
        setattr(config, name, str(raw.get(name) or ""))
    config.survey_provider = normalize_survey_provider(
        raw.get("survey_provider"), default=detect_survey_provider(config.url)
    )
    allow_weixin = raw.get("allow_weixin")
    if allow_weixin is not None and not isinstance(allow_weixin, bool):
        raise ValueError("allow_weixin 必须为布尔值或空值")
    config.allow_weixin = allow_weixin
    for name in ("target", "threads", "reverse_fill_start_row"):
        setattr(config, name, max(1, _coerce_int(raw.get(name), 1)))
    config.reverse_fill_threads = max(
        1, _coerce_int(raw.get("reverse_fill_threads"), config.threads or 1)
    )
    config.submit_interval = normalize_submit_interval(raw.get("submit_interval"))
    config.answer_duration = normalize_answer_duration_range(raw.get("answer_duration"))
    config.answer_datetime_window = normalize_answer_datetime_window(
        raw.get("answer_datetime_window")
    )
    proxy_source = str(raw.get("proxy_source") or "default").strip().lower()
    config.proxy_source = (
        proxy_source if proxy_source in ("default", "benefit", "custom") else "default"
    )
    config.custom_proxy_api = safe_proxy_address(str(raw.get("custom_proxy_api") or ""))
    raw_area_code = raw.get("proxy_area_code")
    config.proxy_area_code = None if raw_area_code is None else str(raw_area_code)
    config.random_ua_ratios = _normalize_user_agent_ratios(raw.get("random_ua_ratios"))
    config.weixin_random_ua_ratios = _normalize_user_agent_ratios(
        raw.get("weixin_random_ua_ratios"), default=config.weixin_random_ua_ratios
    )
    for field_name, default in _BOOL_CONFIG_SPECS:
        setattr(config, field_name, normalize_bool(raw.get(field_name, default), default))
    try:
        max_attempts = raw.get("max_submit_attempts", 0)
        if not isinstance(max_attempts, (str, int, float, bytes)):
            raise TypeError("max_submit_attempts 必须为整数")
        config.max_submit_attempts = max(0, int(max_attempts))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("max_submit_attempts 必须为整数") from exc
    config.psycho_target_alpha = normalize_target_alpha(
        raw.get("psycho_target_alpha"), default=config.psycho_target_alpha
    )
    fmt = str(raw.get("reverse_fill_format") or REVERSE_FILL_FORMAT_AUTO).strip().lower()
    config.reverse_fill_format = fmt if fmt in _REVERSE_FILL_FORMATS else REVERSE_FILL_FORMAT_AUTO
    config.scheduled_wait_manual_completion = (
        False
        if config.scheduled_ai_review_enabled
        else normalize_bool(raw.get("scheduled_wait_manual_completion", True), True)
    )
    config.scheduled_ai_review_system_prompt = str(
        raw.get("scheduled_ai_review_system_prompt") or ""
    ).strip()
    raw_prefill = raw.get("scheduled_prefill_rules")
    config.scheduled_prefill_rules = [
        {"keyword": kw, "answer": ans}
        for item in (raw_prefill if isinstance(raw_prefill, list) else [])
        if isinstance(item, dict)
        for kw, ans in [
            (str(item.get("keyword") or "").strip(), str(item.get("answer") or "").strip())
        ]
        if kw or ans
    ]
    config.dimension_groups = _normalize_dimension_groups(raw.get("dimension_groups"))
    raw_rules = raw.get("answer_rules")
    config.answer_rules = [
        normalized
        for item in (raw_rules if isinstance(raw_rules, list) else [])
        if (normalized := normalize_rule_dict(item))
    ]
    _load_ai_settings(config, raw)
    _load_questions(config, raw)
    return config


def _load_ai_settings(config: RuntimeConfig, raw: dict[str, object]) -> None:
    has_ai_keys = any(key in raw for key in _AI_SETTING_KEYS)
    mode = str(raw.get("ai_config_mode") or ("override" if has_ai_keys else "inherit"))
    config.ai_config_mode = mode if mode in {"inherit", "override"} else "inherit"
    if has_ai_keys:
        config.ai_mode = "provider"
        config.ai_provider = "custom"
        for field_name, default in (
            ("ai_api_key", ""),
            ("ai_base_url", ""),
            ("ai_api_protocol", "auto"),
            ("ai_model", ""),
            ("ai_system_prompt", ""),
        ):
            setattr(config, field_name, str(raw.get(field_name) or default))


def _load_questions(config: RuntimeConfig, raw: dict[str, object]) -> None:
    config.question_entries = []
    raw_entries = raw.get("question_entries")
    for item in raw_entries if isinstance(raw_entries, list) else []:
        if not isinstance(item, dict):
            raise ValueError("question_entries 必须由对象组成")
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
            if isinstance(item, dict) and (unknown := set(item) - _SURVEY_QUESTION_META_FIELDS):
                logging.warning("忽略题目元数据中的未知字段：%s", ", ".join(sorted(unknown)))
        normalized_questions = ensure_questions_provider_fields(
            questions_info_data, default_provider=config.survey_provider
        )
        config.questions_info = ensure_survey_question_metas(
            normalized_questions, default_provider=config.survey_provider
        )
        for raw_item, question in zip(questions_info_data, config.questions_info, strict=False):
            if isinstance(raw_item, dict) and (
                stable_id := str(raw_item.get("question_id") or "").strip()
            ):
                set_question_id(question, stable_id)
    else:
        config.questions_info = []
    config.answer_rules, _ = sanitize_answer_rules(config.answer_rules, config.questions_info or [])


def serialize_runtime_config(
    config: RuntimeConfig, *, include_secrets: bool = False
) -> dict[str, object]:
    payload: dict[str, object] = {
        name: getattr(config, name) for name in _RUNTIME_CONFIG_SCALAR_FIELDS
    }
    payload.update(_clone_runtime_containers(config))
    payload["custom_proxy_api"] = safe_proxy_address(config.custom_proxy_api)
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


def deserialize_runtime_config(payload: dict[str, object]) -> RuntimeConfig:
    return normalize_runtime_config_payload(payload)
