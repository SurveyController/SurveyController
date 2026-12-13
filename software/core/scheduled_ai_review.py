from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.config.schema import RuntimeConfig
from software.core.scheduled_prefill import (
    _LOCATION_SPLIT_RE,
    _MULTI_VALUE_SPLIT_RE,
    ScheduledPrefillMatchItem,
    ScheduledPrefillMatchReport,
    _parse_option_answer_with_fill,
    _resolve_option_match,
    _set_option_fill_text,
    _set_single_choice_weight,
)
from software.integrations.ai.client import acall_ai_completion
from software.integrations.ai.settings import get_ai_settings

DEFAULT_SCHEDULED_AI_REVIEW_SYSTEM_PROMPT = (
    "你是负责问卷填写的 AI 预填与复核助手。\n"
    "你会收到问卷标题、用户预先配置的预填规则上下文（个人资料/偏好），"
    "以及问卷开放后每道题的题干、题型、可选项与当前规则匹配结果。\n"
    "请完成两项任务：\n"
    "1. 复核已命中规则的题目：若存在明显错配（例如把学号填进手机号、选错选项等），请在 answers 中给出修正答案；\n"
    "2. 补全未命中规则或匹配歧义的题目：结合用户预填上下文与题干语义，在 answers 中直接给出合理答案。\n\n"
    "answers 中各题型的 answer 格式：\n"
    "- 单行填空：字符串\n"
    '- 多项填空：字符串数组（按空位顺序，例如 ["答案1", "答案2"]）\n'
    '- 地区题："省/市/区" 字符串\n'
    '- 单选/下拉/量表/多级下拉：精确选项文本或选项序号（若选项带填空可用 "选项::填空内容"）\n'
    '- 多选：选项文本或序号数组（例如 ["选项A", "选项B"]）\n'
    '- 矩阵题：按行顺序的选项文本数组（例如 ["非常同意", "同意"]）\n\n'
    "请只输出严格合法的 JSON 对象，不要输出任何额外解释或 Markdown 文本，格式如下：\n"
    '{"approved": true, "summary": "已完成复核并补全未匹配题目", '
    '"answers": [{"question_num": 2, "answer": "技术部"}], "issues": []}\n'
    "仅在无法确定且确实不能提交时将 approved 设为 false，并在 issues 中说明原因：\n"
    '{"approved": false, "summary": "缺少关键必填信息", "answers": [], '
    '"issues": [{"question_num": 3, "reason": "需要真实验证码，无法自动推断"}]}'
)

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ScheduledAIReviewIssue:
    question_num: int
    reason: str


@dataclass(frozen=True)
class ScheduledAIReviewAnswer:
    question_num: int
    answer: Any


@dataclass(frozen=True)
class ScheduledAIReviewResult:
    approved: bool
    summary: str = ""
    answers: tuple[ScheduledAIReviewAnswer, ...] = ()
    issues: tuple[ScheduledAIReviewIssue, ...] = ()
    raw_response: str = ""


def get_default_scheduled_ai_review_system_prompt() -> str:
    return DEFAULT_SCHEDULED_AI_REVIEW_SYSTEM_PROMPT


def resolve_scheduled_ai_review_prompt(base_config: RuntimeConfig) -> str:
    custom = str(getattr(base_config, "scheduled_ai_review_system_prompt", "") or "").strip()
    return custom or DEFAULT_SCHEDULED_AI_REVIEW_SYSTEM_PROMPT


def resolve_scheduled_ai_config(base_config: RuntimeConfig) -> dict[str, Any]:
    stored = get_ai_settings()
    use_override = getattr(base_config, "ai_config_mode", "inherit") == "override"
    provider = str(
        (base_config.ai_provider if use_override else "") or stored.get("provider") or "custom"
    ).strip()
    api_key = str(
        (base_config.ai_api_key if use_override else "")
        or base_config.ai_api_key
        or stored.get("api_key")
        or ""
    ).strip()
    base_url = str(
        (base_config.ai_base_url if use_override else "")
        or base_config.ai_base_url
        or stored.get("base_url")
        or ""
    ).strip()
    api_protocol = str(
        (base_config.ai_api_protocol if use_override else "")
        or stored.get("api_protocol")
        or "auto"
    ).strip()
    model = str(
        (base_config.ai_model if use_override else "")
        or base_config.ai_model
        or stored.get("model")
        or ""
    ).strip()
    return {
        "ai_mode": "provider",
        "provider": provider or "custom",
        "api_key": api_key,
        "base_url": base_url,
        "api_protocol": api_protocol or "auto",
        "model": model,
    }


def _describe_entry_answer(
    question: SurveyQuestionMeta,
    entry: QuestionEntry,
    match_item: ScheduledPrefillMatchItem | None,
) -> str:
    if match_item is not None and match_item.applied_summary:
        return match_item.applied_summary
    q_type = str(entry.question_type or "")
    if (bool(question.is_location) or bool(entry.is_location)) and entry.location_parts:
        return "-".join(str(part) for part in entry.location_parts)
    if q_type in {"text", "multi_text"}:
        texts = [str(text).strip() for text in list(entry.texts or []) if str(text).strip()]
        return " / ".join(texts) if texts else "（未预填）"
    option_texts = [str(item or "") for item in list(question.option_texts or [])]
    if q_type in {"single", "dropdown", "scale", "multilevel_dropdown", "multiple"}:
        raw_weights = (
            entry.custom_weights if isinstance(entry.custom_weights, list) else entry.probabilities
        )
        weights = list(raw_weights) if isinstance(raw_weights, list) else []
        selected: list[str] = []
        for idx, weight in enumerate(weights):
            if isinstance(weight, (int, float)) and float(weight) > 0:
                label = option_texts[idx] if idx < len(option_texts) else f"选项{idx + 1}"
                selected.append(label)
        return "、".join(selected) if selected else "（未预填）"
    return "（默认填充）"


def build_scheduled_ai_review_payload(
    *,
    survey_title: str,
    questions_info: Sequence[SurveyQuestionMeta],
    entries: Sequence[QuestionEntry],
    report: ScheduledPrefillMatchReport,
    rules: Sequence[Mapping[str, Any]] = (),
) -> str:
    question_by_num = {int(q.num or 0): q for q in questions_info}
    item_by_num = {int(item.question_num): item for item in report.items}

    lines: list[str] = [f"问卷标题：{survey_title or '未命名问卷'}"]
    valid_rules = [
        f"{str(rule.get('keyword') or '').strip()} => {str(rule.get('answer') or '').strip()}"
        for rule in rules
        if str(rule.get("keyword") or "").strip() and str(rule.get("answer") or "").strip()
    ]
    if valid_rules:
        lines.append("用户预填上下文规则：")
        lines.extend(f"- {text}" for text in valid_rules)

    lines.append("问卷题目与当前预填状态：")
    for idx, entry in enumerate(entries):
        q_num = int(entry.question_num or 0)
        question = question_by_num.get(q_num)
        if question is None and idx < len(questions_info):
            question = questions_info[idx]
        if question is None:
            continue
        match_item = item_by_num.get(q_num)
        q_title = str(question.title or entry.question_title or "未命名题目").strip()
        q_type = (
            "location"
            if (bool(question.is_location) or bool(entry.is_location))
            else str(entry.question_type or "unknown")
        )
        required_tag = "必填" if bool(getattr(question, "required", False)) else "选填"
        option_texts = [str(opt or "").strip() for opt in list(question.option_texts or [])]
        answer_desc = _describe_entry_answer(question, entry, match_item)
        if match_item is not None and match_item.matched:
            status_desc = f"已命中规则（{match_item.rule_keyword}）"
        elif match_item is not None and match_item.error_detail:
            status_desc = f"规则匹配异常（{match_item.error_detail}）"
        else:
            status_desc = "未命中规则（需 AI 补全）"
        detail = (
            f"第{q_num}题 [{q_type}/{required_tag}] {q_title} | "
            f"状态：{status_desc} | 当前预填：{answer_desc}"
        )
        if option_texts:
            numbered_options = [f"{i + 1}.{opt}" for i, opt in enumerate(option_texts)]
            detail += f" | 可选项：{', '.join(numbered_options)}"
        if q_type == "multi_text":
            labels = [str(lbl or "").strip() for lbl in list(question.text_input_labels or [])]
            blank_count = max(
                len(labels), int(question.text_inputs or 0), len(entry.texts or []), 1
            )
            detail += f" | 空位数：{blank_count}"
            if any(labels):
                detail += f" | 空位标签：{', '.join(labels)}"
        if q_type == "matrix":
            row_texts = [str(row or "").strip() for row in list(question.row_texts or [])]
            if row_texts:
                detail += f" | 矩阵行：{', '.join(row_texts)}"
        lines.append(detail)
    return "\n".join(lines)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("AI 复核返回内容为空")
    fenced = _CODE_FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError(f"AI 复核返回不是合法 JSON：{text[:120]}") from None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"AI 复核返回 JSON 解析失败：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("AI 复核返回必须是 JSON 对象")
    return parsed


def parse_scheduled_ai_review_response(raw_text: str) -> ScheduledAIReviewResult:
    data = _extract_json_object(raw_text)
    raw_approved = data.get("approved")
    if isinstance(raw_approved, bool):
        approved = raw_approved
    elif isinstance(raw_approved, str):
        approved = raw_approved.strip().lower() in {"true", "yes", "1", "ok", "pass"}
    else:
        approved = False

    summary = str(data.get("summary") or "").strip()

    answers: list[ScheduledAIReviewAnswer] = []
    raw_answers = data.get("answers")
    if isinstance(raw_answers, list):
        for raw_answer in raw_answers:
            if not isinstance(raw_answer, Mapping):
                continue
            try:
                q_num = int(raw_answer.get("question_num") or 0)
            except TypeError, ValueError:
                q_num = 0
            if q_num > 0 and "answer" in raw_answer and raw_answer.get("answer") is not None:
                answers.append(
                    ScheduledAIReviewAnswer(question_num=q_num, answer=raw_answer.get("answer"))
                )

    raw_issues = data.get("issues")
    issues: list[ScheduledAIReviewIssue] = []
    if isinstance(raw_issues, list):
        for raw_issue in raw_issues:
            if not isinstance(raw_issue, Mapping):
                continue
            try:
                q_num = int(raw_issue.get("question_num") or 0)
            except TypeError, ValueError:
                q_num = 0
            reason = str(raw_issue.get("reason") or raw_issue.get("message") or "").strip()
            if q_num > 0 and reason:
                issues.append(ScheduledAIReviewIssue(question_num=q_num, reason=reason))

    if issues:
        approved = False
    if not approved and not summary:
        summary = "；".join(f"第{item.question_num}题：{item.reason}" for item in issues) or (
            "AI 复核未通过"
        )
    return ScheduledAIReviewResult(
        approved=approved,
        summary=summary,
        answers=tuple(answers),
        issues=tuple(issues),
        raw_response=str(raw_text or "").strip(),
    )


def _apply_single_ai_answer(
    question: SurveyQuestionMeta,
    entry: QuestionEntry,
    raw_answer: Any,
) -> tuple[bool, str, str]:
    q_type = str(entry.question_type or "")
    option_texts = [str(item or "") for item in list(question.option_texts or [])]
    option_count = max(len(option_texts), int(entry.option_count or question.options or 0))

    if bool(question.is_location) or bool(entry.is_location):
        if isinstance(raw_answer, list):
            parts = [str(item or "").strip() for item in raw_answer if str(item or "").strip()][:3]
            raw_text = "/".join(parts)
        else:
            raw_text = str(raw_answer or "").strip()
            parts = [p.strip() for p in _LOCATION_SPLIT_RE.split(raw_text) if p.strip()][:3]
        if not parts:
            return False, "", "AI 返回的地区答案格式无效"
        entry.location_parts = parts
        entry.texts = [raw_text]
        return True, "-".join(parts), ""

    if q_type == "text":
        text = str(raw_answer or "").strip()
        if not text:
            return False, "", "AI 返回的文本答案为空"
        entry.texts = [text]
        entry.text_random_mode = "none"
        entry.ai_enabled = False
        return True, text, ""

    if q_type == "multi_text":
        labels = [str(lbl or "") for lbl in list(question.text_input_labels or [])]
        blank_count = max(len(labels), int(question.text_inputs or 0), len(entry.texts or []), 1)
        if isinstance(raw_answer, list):
            parts = [str(item or "").strip() for item in raw_answer]
        else:
            raw_str = str(raw_answer or "").strip()
            parts = [p.strip() for p in _MULTI_VALUE_SPLIT_RE.split(raw_str) if p.strip()]
        filled = list(entry.texts or [""] * blank_count)
        if len(filled) < blank_count:
            filled.extend([""] * (blank_count - len(filled)))
        for idx in range(min(blank_count, len(parts))):
            if parts[idx]:
                filled[idx] = parts[idx]
        if not any(filled):
            return False, "", "AI 返回的多项填空答案为空"
        entry.texts = filled
        entry.ai_enabled = False
        entry.multi_text_blank_modes = ["none"] * blank_count
        entry.multi_text_blank_ai_flags = [False] * blank_count
        return True, " / ".join(filled), ""

    if q_type in {"single", "dropdown", "scale", "multilevel_dropdown"}:
        option_target, fill_text = _parse_option_answer_with_fill(str(raw_answer or ""))
        selected_idx, err = _resolve_option_match(option_texts, option_target)
        if selected_idx is None:
            return False, "", err or "无法匹配单选选项"
        _set_single_choice_weight(entry, option_count, selected_idx)
        if fill_text:
            _set_option_fill_text(entry, option_count, selected_idx, fill_text)
        chosen = (
            option_texts[selected_idx]
            if selected_idx < len(option_texts)
            else str(selected_idx + 1)
        )
        return True, chosen, ""

    if q_type == "multiple":
        if isinstance(raw_answer, list):
            targets = [str(item or "").strip() for item in raw_answer if str(item or "").strip()]
        else:
            targets = [
                p.strip() for p in _MULTI_VALUE_SPLIT_RE.split(str(raw_answer or "")) if p.strip()
            ]
        selected_indices: list[int] = []
        for target in targets:
            option_target, fill_text = _parse_option_answer_with_fill(target)
            idx, err = _resolve_option_match(option_texts, option_target)
            if idx is None:
                return False, "", f"选项「{target}」{err or '无法匹配'}"
            if idx not in selected_indices:
                selected_indices.append(idx)
            if fill_text:
                _set_option_fill_text(entry, option_count, idx, fill_text)
        if not selected_indices:
            return False, "", "AI 返回的多选答案为空"
        weights = [100.0 if idx in selected_indices else 0.0 for idx in range(max(1, option_count))]
        entry.custom_weights = weights
        entry.probabilities = list(weights)
        entry.distribution_mode = "custom"
        labels_out = [
            option_texts[idx] if idx < len(option_texts) else str(idx + 1)
            for idx in selected_indices
        ]
        return True, "、".join(labels_out), ""

    if q_type == "matrix":
        row_texts = [str(r or "") for r in list(question.row_texts or [])]
        row_count = max(len(row_texts), int(entry.rows or question.rows or 0))
        if row_count <= 0 or option_count <= 0:
            return False, "", "矩阵题结构无效"
        row_targets: list[str] = []
        if isinstance(raw_answer, list):
            row_targets = [str(item or "").strip() for item in raw_answer]
        elif isinstance(raw_answer, Mapping):
            row_targets = [
                str(
                    raw_answer.get(row_texts[idx] if idx < len(row_texts) else str(idx + 1)) or ""
                ).strip()
                for idx in range(row_count)
            ]
        else:
            single_val = str(raw_answer or "").strip()
            row_targets = [single_val] * row_count
        if len(row_targets) < row_count:
            return False, "", "AI 返回的矩阵行答案数量不足"
        matrix_weights: list[list[float]] = []
        for r_idx in range(row_count):
            selected, err = _resolve_option_match(option_texts, row_targets[r_idx])
            if selected is None:
                return False, "", f"第{r_idx + 1}行{err or '无法匹配选项'}"
            matrix_weights.append(
                [100.0 if c_idx == selected else 0.0 for c_idx in range(option_count)]
            )
        entry.custom_weights = matrix_weights
        entry.probabilities = [list(row) for row in matrix_weights]
        entry.distribution_mode = "custom"
        return True, f"AI 补全矩阵（{row_count}/{row_count}）", ""

    return False, "", f"暂不支持 AI 自动回写题型：{q_type}"


def apply_ai_review_to_entries_and_report(
    questions_info: Sequence[SurveyQuestionMeta],
    entries: Sequence[QuestionEntry],
    report: ScheduledPrefillMatchReport,
    review: ScheduledAIReviewResult,
) -> ScheduledPrefillMatchReport:
    question_by_num = {int(q.num or 0): q for q in questions_info}
    entry_by_num = {int(e.question_num or 0): e for e in entries}
    answer_by_num = {item.question_num: item.answer for item in review.answers}
    issues_by_num: dict[int, list[str]] = {}
    for issue in review.issues:
        issues_by_num.setdefault(issue.question_num, []).append(issue.reason)

    updated_items: list[ScheduledPrefillMatchItem] = []
    unmatched_nums: list[int] = []
    matched_count = 0

    for item in report.items:
        q_num = item.question_num
        next_item = item
        if q_num in answer_by_num:
            question = question_by_num.get(q_num)
            entry = entry_by_num.get(q_num)
            if question is not None and entry is not None:
                ok, summary_text, err_detail = _apply_single_ai_answer(
                    question, entry, answer_by_num[q_num]
                )
                if ok:
                    next_item = replace(
                        next_item,
                        matched=True,
                        rule_keyword=next_item.rule_keyword or "AI 预填",
                        applied_summary=summary_text,
                        error_detail="",
                    )
                else:
                    next_item = replace(
                        next_item,
                        matched=False,
                        error_detail=f"AI 答案回写失败：{err_detail}",
                    )
        issue_reasons = issues_by_num.get(q_num)
        if issue_reasons:
            review_detail = f"AI 复核未通过：{'；'.join(issue_reasons)}"
            combined_detail = (
                f"{next_item.error_detail}；{review_detail}"
                if next_item.error_detail
                else review_detail
            )
            next_item = replace(next_item, matched=False, error_detail=combined_detail)

        updated_items.append(next_item)
        if next_item.matched:
            matched_count += 1
        else:
            unmatched_nums.append(q_num)

    failed_items = tuple(item for item in updated_items if item.error_detail)
    return ScheduledPrefillMatchReport(
        total_questions=len(updated_items),
        matched_questions=matched_count,
        unmatched_question_nums=tuple(unmatched_nums),
        items=tuple(updated_items),
        failed_items=failed_items,
    )


async def areview_scheduled_prefill(
    *,
    survey_title: str,
    questions_info: Sequence[SurveyQuestionMeta],
    entries: Sequence[QuestionEntry],
    report: ScheduledPrefillMatchReport,
    rules: Sequence[Mapping[str, Any]],
    base_config: RuntimeConfig,
) -> ScheduledAIReviewResult:
    ai_config = resolve_scheduled_ai_config(base_config)
    system_prompt = resolve_scheduled_ai_review_prompt(base_config)
    user_prompt = build_scheduled_ai_review_payload(
        survey_title=survey_title,
        questions_info=questions_info,
        entries=entries,
        report=report,
        rules=rules,
    )
    raw_text = await acall_ai_completion(
        user_prompt,
        system_prompt=system_prompt,
        config=ai_config,
        max_tokens=1200,
        temperature=0.1,
    )
    return parse_scheduled_ai_review_response(raw_text)


def review_scheduled_prefill(
    *,
    survey_title: str,
    questions_info: Sequence[SurveyQuestionMeta],
    entries: Sequence[QuestionEntry],
    report: ScheduledPrefillMatchReport,
    rules: Sequence[Mapping[str, Any]],
    base_config: RuntimeConfig,
) -> ScheduledAIReviewResult:
    return asyncio.run(
        areview_scheduled_prefill(
            survey_title=survey_title,
            questions_info=questions_info,
            entries=entries,
            report=report,
            rules=rules,
            base_config=base_config,
        )
    )


__all__ = [
    "DEFAULT_SCHEDULED_AI_REVIEW_SYSTEM_PROMPT",
    "ScheduledAIReviewAnswer",
    "ScheduledAIReviewIssue",
    "ScheduledAIReviewResult",
    "apply_ai_review_to_entries_and_report",
    "areview_scheduled_prefill",
    "build_scheduled_ai_review_payload",
    "get_default_scheduled_ai_review_system_prompt",
    "parse_scheduled_ai_review_response",
    "resolve_scheduled_ai_config",
    "resolve_scheduled_ai_review_prompt",
    "review_scheduled_prefill",
]
