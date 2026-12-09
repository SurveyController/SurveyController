from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from surveycore.core.questions.config import QuestionEntry, build_default_question_entries
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta

from software.core.config.schema import RuntimeConfig
from software.core.config.user_agents import WECHAT_ONLY_USER_AGENT_RATIOS
from software.providers.common import SURVEY_PROVIDER_WJX

DEFAULT_SCHEDULED_PREFILL_RULES: tuple[dict[str, str], ...] = (
    {"keyword": "姓名", "answer": ""},
    {"keyword": "学号", "answer": ""},
    {"keyword": "学院", "answer": ""},
    {"keyword": "专业", "answer": ""},
    {"keyword": "班级", "answer": ""},
    {"keyword": "联系方式", "answer": ""},
    {"keyword": "手机", "answer": ""},
    {"keyword": "微信号", "answer": ""},
    {"keyword": "邮箱", "answer": ""},
)

_TITLE_PREFIX_RE = re.compile(r"^\s*(?:第?\s*\d+\s*题|[（(]?\d+[)）]?)\s*[.、:：)\]]*\s*")
_PUNCT_RE = re.compile(r"[\s\*＊:：?？!！,，。;；、()（）\[\]【】《》“”\"'‘’\-—_/+]+")
_MULTI_VALUE_SPLIT_RE = re.compile(r"[|｜,，、;\n]+")
_LOCATION_SPLIT_RE = re.compile(r"[/\\\-\s,，]+")
_AGREEMENT_TITLE_KEYWORDS = ("同意", "知情", "承诺", "隐私", "已阅读", "确认")
_AGREEMENT_OPTION_KEYWORDS = ("同意", "确认", "已知晓", "已阅读", "是", "接受")


@dataclass(frozen=True)
class ScheduledPrefillRule:
    keyword: str
    answer: str


@dataclass(frozen=True)
class ScheduledPrefillMatchItem:
    question_num: int
    question_title: str
    question_type: str
    matched: bool
    rule_keyword: str = ""
    applied_summary: str = ""


@dataclass(frozen=True)
class ScheduledPrefillMatchReport:
    total_questions: int
    matched_questions: int
    unmatched_question_nums: tuple[int, ...] = ()
    items: tuple[ScheduledPrefillMatchItem, ...] = ()


def normalize_scheduled_prefill_rules(
    raw_rules: Sequence[Mapping[str, Any] | ScheduledPrefillRule] | None,
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in list(raw_rules or ()):
        if isinstance(item, ScheduledPrefillRule):
            keyword = str(item.keyword or "").strip()
            answer = str(item.answer or "").strip()
        elif isinstance(item, Mapping):
            keyword = str(item.get("keyword") or "").strip()
            answer = str(item.get("answer") or "").strip()
        else:
            continue
        if not keyword and not answer:
            continue
        normalized.append({"keyword": keyword, "answer": answer})
    return normalized


def _normalize_match_text(text: str) -> str:
    cleaned = _TITLE_PREFIX_RE.sub("", str(text or "").strip())
    return _PUNCT_RE.sub("", cleaned).lower()


def _score_keyword_match(title: str, keyword: str) -> int:
    norm_title = _normalize_match_text(title)
    norm_keyword = _normalize_match_text(keyword)
    if not norm_title or not norm_keyword:
        return 0
    if norm_title == norm_keyword:
        return 1000 + len(norm_keyword)
    if norm_keyword in norm_title:
        return 500 + len(norm_keyword)
    if len(norm_title) >= 2 and norm_title in norm_keyword:
        return 250 + len(norm_title)
    parts = [part for part in re.split(r"[\s/|｜,，、]+", keyword.strip()) if part]
    if len(parts) > 1:
        best = 0
        for part in parts:
            norm_part = _normalize_match_text(part)
            if not norm_part:
                continue
            if norm_title == norm_part:
                best = max(best, 900 + len(norm_part))
            elif norm_part in norm_title:
                best = max(best, 450 + len(norm_part))
        if best > 0:
            return best
    return 0


def _find_best_rule(
    title: str,
    rules: Sequence[ScheduledPrefillRule],
) -> ScheduledPrefillRule | None:
    best_rule: ScheduledPrefillRule | None = None
    best_score = 0
    for rule in rules:
        if not rule.keyword or not rule.answer:
            continue
        score = _score_keyword_match(title, rule.keyword)
        if score > best_score:
            best_score = score
            best_rule = rule
    return best_rule


def _parse_option_answer_with_fill(answer: str) -> tuple[str, str]:
    text = str(answer or "").strip()
    if "::" in text:
        option_part, fill_part = text.split("::", 1)
        return option_part.strip(), fill_part.strip()
    return text, ""


def _match_option_index(option_texts: Sequence[str], target: str) -> int | None:
    if not option_texts:
        return None
    raw_target = str(target or "").strip()
    if not raw_target:
        return None
    norm_target = _normalize_match_text(raw_target)

    for idx, option in enumerate(option_texts):
        if _normalize_match_text(option) == norm_target and norm_target:
            return idx

    best_idx: int | None = None
    best_score = 0
    for idx, option in enumerate(option_texts):
        norm_opt = _normalize_match_text(option)
        if not norm_opt or not norm_target:
            continue
        if norm_target in norm_opt:
            score = 500 - max(0, len(norm_opt) - len(norm_target))
        elif len(norm_opt) >= 2 and norm_opt in norm_target:
            score = 300 + len(norm_opt)
        else:
            score = 0
        if score > best_score:
            best_score = score
            best_idx = idx
    if best_idx is not None:
        return best_idx

    if raw_target.isascii() and raw_target.isdigit():
        idx = int(raw_target) - 1
        if 0 <= idx < len(option_texts):
            return idx
    if len(raw_target) == 1 and raw_target.isascii() and raw_target.isalpha():
        idx = ord(raw_target.upper()) - ord("A")
        if 0 <= idx < len(option_texts):
            return idx
    return None


def _match_agreement_option_index(title: str, option_texts: Sequence[str]) -> int | None:
    norm_title = _normalize_match_text(title)
    if not any(token in norm_title for token in _AGREEMENT_TITLE_KEYWORDS):
        return None
    for idx, option in enumerate(option_texts):
        norm_opt = _normalize_match_text(option)
        if any(token in norm_opt for token in _AGREEMENT_OPTION_KEYWORDS):
            if "不同意" in norm_opt or "拒绝" in norm_opt or "否" == norm_opt:
                continue
            return idx
    return None


def _set_single_choice_weight(entry: QuestionEntry, option_count: int, selected_idx: int) -> None:
    count = max(1, int(option_count or 1))
    weights = [100.0 if idx == selected_idx else 0.0 for idx in range(count)]
    entry.custom_weights = weights
    entry.probabilities = list(weights)
    entry.distribution_mode = "custom"


def _set_option_fill_text(
    entry: QuestionEntry,
    option_count: int,
    selected_idx: int,
    fill_text: str,
) -> None:
    if not fill_text:
        return
    count = max(1, int(option_count or 1))
    current = list(entry.option_fill_texts or [""] * count)
    if len(current) < count:
        current.extend([""] * (count - len(current)))
    current[selected_idx] = fill_text
    entry.option_fill_texts = current


def _apply_rule_to_entry(
    question: SurveyQuestionMeta,
    entry: QuestionEntry,
    rules: Sequence[ScheduledPrefillRule],
) -> ScheduledPrefillMatchItem:
    q_num = int(question.num or entry.question_num or 0)
    q_title = str(question.title or entry.question_title or "")
    q_type = str(entry.question_type or "")
    option_texts = [str(item or "") for item in list(question.option_texts or [])]
    option_count = max(len(option_texts), int(entry.option_count or question.options or 0))

    if q_type == "multi_text":
        labels = [str(label or "") for label in list(question.text_input_labels or [])]
        blank_count = max(len(labels), int(question.text_inputs or 0), len(entry.texts or []), 1)
        filled_texts = list(entry.texts or [""] * blank_count)
        if len(filled_texts) < blank_count:
            filled_texts.extend([""] * (blank_count - len(filled_texts)))
        matched_keywords: list[str] = []
        any_matched = False
        for idx in range(blank_count):
            label = labels[idx] if idx < len(labels) else ""
            sub_rule = _find_best_rule(label or q_title, rules)
            if sub_rule is not None:
                filled_texts[idx] = sub_rule.answer
                matched_keywords.append(sub_rule.keyword)
                any_matched = True
        if not any_matched:
            whole_rule = _find_best_rule(q_title, rules)
            if whole_rule is not None:
                parts = [
                    p.strip() for p in _MULTI_VALUE_SPLIT_RE.split(whole_rule.answer) if p.strip()
                ]
                if parts:
                    for idx in range(min(blank_count, len(parts))):
                        filled_texts[idx] = parts[idx]
                    matched_keywords.append(whole_rule.keyword)
                    any_matched = True
        if any_matched:
            entry.texts = filled_texts
            entry.ai_enabled = False
            entry.multi_text_blank_modes = ["none"] * blank_count
            entry.multi_text_blank_ai_flags = [False] * blank_count
            return ScheduledPrefillMatchItem(
                question_num=q_num,
                question_title=q_title,
                question_type=q_type,
                matched=True,
                rule_keyword=",".join(dict.fromkeys(matched_keywords)),
                applied_summary=" / ".join(filled_texts),
            )
        return ScheduledPrefillMatchItem(
            question_num=q_num,
            question_title=q_title,
            question_type=q_type,
            matched=False,
        )

    if q_type == "matrix":
        row_texts = [str(r or "") for r in list(question.row_texts or [])]
        row_count = max(len(row_texts), int(entry.rows or question.rows or 0))
        if row_count > 0 and option_count > 0:
            raw_matrix = entry.custom_weights if isinstance(entry.custom_weights, list) else []
            matrix_weights: list[list[float]] = []
            matched_keywords = []
            any_matched = False
            for r_idx in range(row_count):
                row_label = row_texts[r_idx] if r_idx < len(row_texts) else q_title
                row_rule = _find_best_rule(row_label, rules) or _find_best_rule(q_title, rules)
                selected = (
                    _match_option_index(option_texts, row_rule.answer)
                    if row_rule is not None
                    else None
                )
                raw_row = raw_matrix[r_idx] if r_idx < len(raw_matrix) else None
                if selected is not None and row_rule is not None:
                    matrix_weights.append(
                        [100.0 if c_idx == selected else 0.0 for c_idx in range(option_count)]
                    )
                    matched_keywords.append(row_rule.keyword)
                    any_matched = True
                elif isinstance(raw_row, list):
                    matrix_weights.append([float(v) for v in raw_row])
                else:
                    matrix_weights.append([1.0] * option_count)
            if any_matched:
                entry.custom_weights = matrix_weights
                entry.probabilities = [list(row) for row in matrix_weights]
                entry.distribution_mode = "custom"
                return ScheduledPrefillMatchItem(
                    question_num=q_num,
                    question_title=q_title,
                    question_type=q_type,
                    matched=True,
                    rule_keyword=",".join(dict.fromkeys(matched_keywords)),
                    applied_summary=f"已匹配矩阵行（{len(matched_keywords)}/{row_count}）",
                )
        return ScheduledPrefillMatchItem(
            question_num=q_num,
            question_title=q_title,
            question_type=q_type,
            matched=False,
        )

    rule = _find_best_rule(q_title, rules)

    if bool(question.is_location) or bool(entry.is_location):
        if rule is not None:
            parts = [p.strip() for p in _LOCATION_SPLIT_RE.split(rule.answer) if p.strip()][:3]
            if parts:
                entry.location_parts = parts
                entry.texts = [rule.answer]
                return ScheduledPrefillMatchItem(
                    question_num=q_num,
                    question_title=q_title,
                    question_type=q_type,
                    matched=True,
                    rule_keyword=rule.keyword,
                    applied_summary="-".join(parts),
                )
        return ScheduledPrefillMatchItem(
            question_num=q_num,
            question_title=q_title,
            question_type=q_type,
            matched=False,
        )

    if q_type == "text":
        if rule is not None:
            entry.texts = [rule.answer]
            entry.text_random_mode = "none"
            entry.ai_enabled = False
            return ScheduledPrefillMatchItem(
                question_num=q_num,
                question_title=q_title,
                question_type=q_type,
                matched=True,
                rule_keyword=rule.keyword,
                applied_summary=rule.answer,
            )
        return ScheduledPrefillMatchItem(
            question_num=q_num,
            question_title=q_title,
            question_type=q_type,
            matched=False,
        )

    if q_type in {"single", "dropdown", "scale", "multilevel_dropdown"}:
        if rule is not None:
            option_target, fill_text = _parse_option_answer_with_fill(rule.answer)
            selected_idx = _match_option_index(option_texts, option_target)
            if selected_idx is not None:
                _set_single_choice_weight(entry, option_count, selected_idx)
                if fill_text:
                    _set_option_fill_text(entry, option_count, selected_idx, fill_text)
                chosen_label = (
                    option_texts[selected_idx]
                    if selected_idx < len(option_texts)
                    else str(selected_idx + 1)
                )
                return ScheduledPrefillMatchItem(
                    question_num=q_num,
                    question_title=q_title,
                    question_type=q_type,
                    matched=True,
                    rule_keyword=rule.keyword,
                    applied_summary=chosen_label,
                )
        agree_idx = _match_agreement_option_index(q_title, option_texts)
        if agree_idx is not None:
            _set_single_choice_weight(entry, option_count, agree_idx)
            return ScheduledPrefillMatchItem(
                question_num=q_num,
                question_title=q_title,
                question_type=q_type,
                matched=True,
                rule_keyword="自动同意协议",
                applied_summary=option_texts[agree_idx],
            )
        return ScheduledPrefillMatchItem(
            question_num=q_num,
            question_title=q_title,
            question_type=q_type,
            matched=False,
        )

    return ScheduledPrefillMatchItem(
        question_num=q_num,
        question_title=q_title,
        question_type=q_type,
        matched=False,
    )


def apply_prefill_rules_to_survey(
    definition: SurveyDefinition,
    raw_rules: Sequence[Mapping[str, Any] | ScheduledPrefillRule],
    *,
    survey_url: str,
) -> tuple[list[SurveyQuestionMeta], list[QuestionEntry], ScheduledPrefillMatchReport]:
    questions = [q for q in list(definition.questions or ()) if not q.is_description]
    entries = build_default_question_entries(
        questions,
        survey_url=survey_url,
        existing_entries=[],
    )
    multilevel_nums = {
        int(question.num or 0)
        for question in questions
        if question.provider_type == "multilevel_dropdown"
    }
    entries = [
        replace(entry, question_type="multilevel_dropdown")
        if int(entry.question_num or 0) in multilevel_nums
        else entry
        for entry in entries
    ]

    normalized = normalize_scheduled_prefill_rules(raw_rules)
    rules = [
        ScheduledPrefillRule(keyword=item["keyword"], answer=item["answer"])
        for item in normalized
        if item["keyword"] and item["answer"]
    ]
    question_by_num = {int(q.num or 0): q for q in questions}
    match_items: list[ScheduledPrefillMatchItem] = []
    unmatched_nums: list[int] = []
    matched_count = 0

    for idx, entry in enumerate(entries):
        q_num = int(entry.question_num or 0)
        question = question_by_num.get(q_num)
        if question is None and idx < len(questions):
            question = questions[idx]
        if question is None:
            continue
        item = _apply_rule_to_entry(question, entry, rules)
        match_items.append(item)
        if item.matched:
            matched_count += 1
        else:
            unmatched_nums.append(item.question_num)

    report = ScheduledPrefillMatchReport(
        total_questions=len(match_items),
        matched_questions=matched_count,
        unmatched_question_nums=tuple(unmatched_nums),
        items=tuple(match_items),
    )
    return questions, entries, report


def build_scheduled_submit_config(
    base_config: RuntimeConfig,
    *,
    url: str,
    definition: SurveyDefinition,
    questions_info: list[SurveyQuestionMeta],
    question_entries: list[QuestionEntry],
    rules: Sequence[Mapping[str, Any] | ScheduledPrefillRule] | None = None,
) -> RuntimeConfig:
    cfg = copy.deepcopy(base_config)
    cfg.url = str(url or base_config.url or "").strip()
    cfg.survey_provider = str(definition.provider or SURVEY_PROVIDER_WJX)
    cfg.survey_title = str(definition.title or base_config.survey_title or "")
    cfg.questions_info = copy.deepcopy(questions_info)
    cfg.question_entries = copy.deepcopy(question_entries)
    if rules is not None:
        cfg.scheduled_prefill_rules = normalize_scheduled_prefill_rules(rules)

    cfg.allow_weixin = True
    cfg.weixin_random_ua_enabled = True
    cfg.weixin_random_ua_ratios = WECHAT_ONLY_USER_AGENT_RATIOS.copy()
    cfg.random_ua_enabled = True
    cfg.random_ua_ratios = {"wechat": 100, "mobile": 0, "pc": 0}

    cfg.target = 1
    cfg.threads = 1
    cfg.submit_interval = (0, 0)
    cfg.answer_duration = (5, 10)
    cfg.reverse_fill_enabled = False
    cfg.fail_stop_enabled = True
    cfg.reliability_mode_enabled = False
    return cfg


__all__ = [
    "DEFAULT_SCHEDULED_PREFILL_RULES",
    "ScheduledPrefillMatchItem",
    "ScheduledPrefillMatchReport",
    "ScheduledPrefillRule",
    "apply_prefill_rules_to_survey",
    "build_scheduled_submit_config",
    "normalize_scheduled_prefill_rules",
]
