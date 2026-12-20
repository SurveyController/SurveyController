from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from surveycore.core.psychometrics.ordinal_options import infer_ordinal_option_mapping
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.app.config import DIMENSION_UNGROUPED

DIMENSION_SUPPORTED_TYPES = {"scale", "score", "matrix"}
ALLOWED_RULE_TYPE_CODES = {"3", "4", "5", "6"}
RULE_TYPE_CODE_LABELS = {"3": "单选题", "4": "多选题", "5": "量表题", "6": "矩阵题"}
CONDITION_MODE_LABELS = {"selected": "选了", "not_selected": "没选"}
ACTION_MODE_LABELS = {"must_select": "只能选", "must_not_select": "不能选"}

_BIAS_TEXT_MAP = {
    "left": "偏左",
    "center": "居中",
    "right": "偏右",
    "custom": "自定义",
}


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def to_optional_nonneg_int(raw: Any) -> int | None:
    if raw is None:
        return None
    val = to_int(raw, -1)
    return val if val >= 0 else None


def to_int_list(values: Any) -> list[int]:
    if not isinstance(values, list):
        return []
    result: set[int] = set()
    for item in values:
        try:
            idx = int(item)
        except Exception:
            continue
        if idx >= 0:
            result.add(idx)
    return sorted(result)


def normalize_question_type_code(value: Any) -> str:
    try:
        return str(value or "").strip()
    except Exception:
        return ""


def build_question_label(question: SurveyQuestionMeta) -> str:
    q_num = question.display_num or question.num
    title = str(question.get("title") or "").strip()
    type_code = normalize_question_type_code(question.get("type_code"))
    type_label = (
        "评价题"
        if type_code == "5" and question.get("is_rating")
        else RULE_TYPE_CODE_LABELS.get(type_code, "")
    )
    suffix = f" [{type_label}]" if type_label else ""
    return f"第{q_num}题：{title}{suffix}" if title else f"第{q_num}题{suffix}"


def build_short_question_label(
    question_map: Mapping[int, SurveyQuestionMeta],
    question_num: int,
    row_index: int | None = None,
) -> str:
    info = question_map.get(question_num)
    if not info:
        return f"第{question_num}题"
    title = str(info.get("title") or "").strip()
    display_num = info.display_num or info.num
    base = f"第{display_num}题 {title}" if title else f"第{display_num}题"
    if len(base) > 20:
        base = f"{base[:19]}…"
    if row_index is None:
        return base
    row_texts = info.get("row_texts") if isinstance(info.get("row_texts"), list) else []
    row_label = (
        str(row_texts[row_index] or "").strip() if 0 <= row_index < len(row_texts) else ""
    ) or f"第{row_index + 1}行"
    return f"{base} / {row_label}"


def format_option_summary(
    question_map: Mapping[int, SurveyQuestionMeta],
    question_num: int,
    option_indices: list[int],
) -> str:
    if not option_indices:
        return "-"
    info = question_map.get(question_num) or {}
    raw_texts = info.get("option_texts")
    opt_texts: list[Any] = raw_texts if isinstance(raw_texts, list) else []
    labels = [
        f"{idx + 1}.{str(opt_texts[idx] or '').strip() or f'选项{idx + 1}'}"
        if isinstance(idx, int) and 0 <= idx < len(opt_texts)
        else f"{idx + 1}"
        for idx in option_indices
    ]
    if len(labels) <= 3:
        return "、".join(labels)
    return f"{'、'.join(labels[:3])} 等{len(labels)}项"


def format_rule_summary(
    rule: Mapping[str, Any],
    question_map: Mapping[int, SurveyQuestionMeta],
) -> tuple[str, str]:
    c_num = to_int(rule.get("condition_question_num"), 0)
    t_num = to_int(rule.get("target_question_num"), 0)
    c_row = to_optional_nonneg_int(rule.get("condition_row_index"))
    t_row = to_optional_nonneg_int(rule.get("target_row_index"))
    c_mode = CONDITION_MODE_LABELS.get(
        str(rule.get("condition_mode") or "selected").strip(),
        "选了",
    )
    a_mode = ACTION_MODE_LABELS.get(
        str(rule.get("action_mode") or "must_select").strip(),
        "只能选",
    )
    c_q = build_short_question_label(question_map, c_num, c_row)
    t_q = build_short_question_label(question_map, t_num, t_row)
    c_opts = format_option_summary(
        question_map, c_num, to_int_list(rule.get("condition_option_indices"))
    )
    t_opts = format_option_summary(
        question_map, t_num, to_int_list(rule.get("target_option_indices"))
    )
    return (f"如果 {c_q} {c_mode} {c_opts}", f"那么 {t_q} {a_mode} {t_opts}")


def normalize_dimension_name(value: Any) -> str | None:
    try:
        text = str(value or "").strip()
    except Exception:
        text = ""
    if not text or text == DIMENSION_UNGROUPED:
        return None
    return text


def entry_dimension_label(entry: QuestionEntry) -> str:
    return normalize_dimension_name(getattr(entry, "dimension", None)) or DIMENSION_UNGROUPED


def question_supports_dimension_grouping(entry: QuestionEntry, info: Any = None) -> bool:
    question_type = str(getattr(entry, "question_type", "") or "").strip().lower()
    if question_type in DIMENSION_SUPPORTED_TYPES:
        return True
    if question_type != "single":
        return False
    option_texts = list(getattr(info, "option_texts", []) or getattr(entry, "texts", []) or [])
    return infer_ordinal_option_mapping(option_texts) is not None


def sanitize_dimension_groups(
    groups: Iterable[Any],
    entries: Iterable[QuestionEntry] | None = None,
) -> list[str]:
    result: list[str] = []
    seen = set()

    def _append(value: Any) -> None:
        normalized = normalize_dimension_name(value)
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        result.append(normalized)

    for item in groups or []:
        _append(item)
    for entry in entries or []:
        _append(getattr(entry, "dimension", None))
    return result


def summarize_bias(entry: QuestionEntry) -> str:
    raw_bias = getattr(entry, "psycho_bias", "custom")
    if isinstance(raw_bias, list):
        normalized = [
            str(item or "custom").strip().lower() for item in raw_bias if str(item or "").strip()
        ]
        if not normalized:
            return _BIAS_TEXT_MAP["custom"]
        unique = []
        seen = set()
        for item in normalized:
            if item in seen:
                continue
            seen.add(item)
            unique.append(_BIAS_TEXT_MAP.get(item, item))
        if len(unique) == 1:
            return unique[0]
        return "按行预设"
    bias = str(raw_bias or "custom").strip().lower()
    return _BIAS_TEXT_MAP.get(bias, bias or _BIAS_TEXT_MAP["custom"])
