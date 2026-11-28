from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_FORMAT_WJX_SCORE,
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_FORMAT_WJX_TEXT,
    REVERSE_FILL_STATUS_FALLBACK,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillSpec,
    reverse_fill_format_label,
)
from software.core.reverse_fill.intent import resolve_reverse_fill_intent

FORMAT_CHOICES: tuple[tuple[str, str], ...] = (
    (REVERSE_FILL_FORMAT_AUTO, "自动识别 (推荐)"),
    (REVERSE_FILL_FORMAT_WJX_SEQUENCE, "问卷星按序号"),
    (REVERSE_FILL_FORMAT_WJX_SCORE, "问卷星按分数"),
    (REVERSE_FILL_FORMAT_WJX_TEXT, "问卷星按文本"),
)

_STATUS_LABELS = {
    "reverse": "正常",
    "reverse_fill": "正常",
    "fallback": "需要处理",
    "fallback_config": "需要处理",
    "blocked": "不支持",
}

_SUCCESS_STATUS_LABELS = {"正常", "已处理"}
_WARNING_STATUS_LABELS = {"需要处理", "可回退"}
_ERROR_STATUS_LABELS = {"不支持"}

_QUESTION_TYPE_LABELS = {
    "single": "单选题",
    "multiple": "多选题",
    "dropdown": "下拉选择题",
    "multilevel_dropdown": "多级下拉题",
    "scale": "量表题",
    "score": "评价题",
    "text": "填空题",
    "multi_text": "多项填空题",
    "matrix": "矩阵题",
    "order": "排序题",
}

_NON_ACTIONABLE_ISSUE_CATEGORIES = {"auto_handled"}


@dataclass(frozen=True)
class ReverseFillPlanItem:
    question_num: int
    question_label: str
    question_type: str
    status_label: str
    badge_level: str
    columns_text: str
    detail_text: str
    is_issue: bool


@dataclass(frozen=True)
class ReverseFillSummary:
    total_questions: int
    normal_count: int
    fallback_count: int
    blocked_count: int
    issue_count: int
    actionable_issue_nums: list[int]
    blocking_count: int
    available_samples: int
    total_samples: int
    target_num: int
    format_label: str
    ready_to_start: bool
    status_level: str
    status_title: str
    status_detail: str


def status_label_for_plan(plan: Any) -> str:
    status = str(getattr(plan, "status", "") or "")
    intent = resolve_reverse_fill_intent(plan)
    if status == REVERSE_FILL_STATUS_FALLBACK and bool(getattr(plan, "fallback_resolved", False)):
        return "已处理"
    if intent.value == "use_configured_answer":
        return "可回退"
    return _STATUS_LABELS.get(status, status)


def status_badge_level_for_label(label: str) -> str:
    normalized = str(label or "").strip()
    if normalized in _SUCCESS_STATUS_LABELS:
        return "success"
    if normalized in _WARNING_STATUS_LABELS:
        return "warning"
    if normalized in _ERROR_STATUS_LABELS:
        return "error"
    return "info"


def question_type_label(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized:
        return ""
    return _QUESTION_TYPE_LABELS.get(normalized, str(value or "").strip())


def is_supported_excel_path(file_path: str) -> bool:
    normalized = str(file_path or "").strip()
    return bool(normalized) and os.path.isfile(normalized) and normalized.lower().endswith(".xlsx")


def actionable_issue_question_nums(spec: ReverseFillSpec) -> list[int]:
    return sorted(
        {
            int(item.question_num or 0)
            for item in list(spec.issues or [])
            if str(getattr(item, "category", "") or "").strip()
            not in _NON_ACTIONABLE_ISSUE_CATEGORIES
            and int(item.question_num or 0) > 0
        }
    )


def build_plan_items(spec: ReverseFillSpec) -> list[ReverseFillPlanItem]:
    issues_by_question: dict[int, list[Any]] = {}
    for issue in list(spec.issues or []):
        key = int(issue.question_num or 0)
        issues_by_question.setdefault(key, []).append(issue)

    items: list[ReverseFillPlanItem] = []
    for plan in list(spec.question_plans or []):
        question_num = int(plan.question_num or 0)
        title_text = str(getattr(plan, "title", "") or "").strip()
        question_label = (
            f"第 {question_num} 题 {title_text}" if title_text else f"第 {question_num} 题"
        )
        status_label = status_label_for_plan(plan)
        badge_level = status_badge_level_for_label(status_label)
        columns_text = " / ".join(list(plan.column_headers or [])) or "未匹配"
        issues = issues_by_question.get(question_num, [])

        detail_lines: list[str] = []
        if issues:
            for issue in issues:
                reason = str(getattr(issue, "reason", "") or "").strip()
                suggestion = str(getattr(issue, "suggestion", "") or "").strip()
                if reason and reason not in detail_lines:
                    detail_lines.append(reason)
                if suggestion and suggestion not in detail_lines:
                    detail_lines.append(suggestion)
        elif badge_level == "success":
            detail_lines.append("可正常反填")
        else:
            detail = str(getattr(plan, "detail", "") or "").strip()
            if detail:
                detail_lines.append(detail)

        items.append(
            ReverseFillPlanItem(
                question_num=question_num,
                question_label=question_label,
                question_type=question_type_label(plan.question_type),
                status_label=status_label,
                badge_level=badge_level,
                columns_text=columns_text,
                detail_text="\n".join(detail_lines) or "可正常反填",
                is_issue=(badge_level != "success") or bool(issues),
            )
        )

    for issue in list(issues_by_question.get(0, [])):
        reason = str(getattr(issue, "reason", "") or "").strip()
        suggestion = str(getattr(issue, "suggestion", "") or "").strip()
        detail_lines = [part for part in (reason, suggestion) if part]
        items.append(
            ReverseFillPlanItem(
                question_num=0,
                question_label="全局",
                question_type=str(getattr(issue, "category", "") or "全局"),
                status_label="不支持",
                badge_level="error",
                columns_text="无",
                detail_text="\n".join(detail_lines) or "存在全局问题",
                is_issue=True,
            )
        )

    return items


def build_spec_summary(
    spec: ReverseFillSpec,
    items: Sequence[ReverseFillPlanItem] | None = None,
) -> ReverseFillSummary:
    plan_items = list(items) if items is not None else build_plan_items(spec)
    question_items = [item for item in plan_items if item.question_num > 0]
    normal_count = sum(1 for item in question_items if item.badge_level == "success")
    fallback_count = sum(1 for item in question_items if item.badge_level == "warning")
    blocked_count = sum(1 for item in question_items if item.badge_level == "error")
    issue_count = sum(1 for item in plan_items if item.is_issue)
    actionable_nums = actionable_issue_question_nums(spec)

    blocking_issues = list(getattr(spec, "blocking_issues", []) or [])
    blocking_count = len(blocking_issues)
    available_samples = max(0, int(getattr(spec, "available_samples", 0) or 0))
    total_samples = max(0, int(getattr(spec, "total_samples", 0) or 0))
    target_num = max(0, int(getattr(spec, "target_num", 0) or 0))
    format_label = reverse_fill_format_label(
        str(getattr(spec, "detected_format", "") or REVERSE_FILL_FORMAT_AUTO)
    )
    ready_to_start = blocking_count == 0 and target_num > 0

    if blocking_count > 0:
        status_level = "error"
        status_title = f"存在 {blocking_count} 项阻塞问题"
        status_detail = str(getattr(blocking_issues[0], "reason", "") or "").strip()
    elif target_num <= 0:
        status_level = "warning"
        status_title = "没有可用样本"
        status_detail = "请调整起始数据行或更换包含有效数据的 Excel 文件"
    elif fallback_count > 0:
        status_level = "warning"
        status_title = f"校验通过，有 {fallback_count} 题按常规配置回退"
        status_detail = ""
    else:
        status_level = "success"
        status_title = "校验通过"
        status_detail = ""

    return ReverseFillSummary(
        total_questions=len(question_items),
        normal_count=normal_count,
        fallback_count=fallback_count,
        blocked_count=blocked_count,
        issue_count=issue_count,
        actionable_issue_nums=actionable_nums,
        blocking_count=blocking_count,
        available_samples=available_samples,
        total_samples=total_samples,
        target_num=target_num,
        format_label=format_label,
        ready_to_start=ready_to_start,
        status_level=status_level,
        status_title=status_title,
        status_detail=status_detail,
    )


def build_plan_rows(spec: ReverseFillSpec) -> list[list[str]]:
    issues_by_question: dict[int, list[Any]] = {}
    for issue in list(spec.issues or []):
        key = int(issue.question_num or 0)
        issues_by_question.setdefault(key, []).append(issue)

    rows: list[list[str]] = []
    for plan in list(spec.question_plans or []):
        question_num = int(plan.question_num or 0)
        issues = issues_by_question.get(question_num, [])
        detail_parts = [text for text in [str(plan.detail or "").strip()] if text]
        suggestion_parts: list[str] = []
        for issue in issues:
            reason = str(issue.reason or "").strip()
            if reason and reason not in detail_parts:
                detail_parts.append(reason)
            suggestion = str(issue.suggestion or "").strip()
            if suggestion and suggestion not in suggestion_parts:
                suggestion_parts.append(suggestion)
        if not issues and str(plan.status or "") == REVERSE_FILL_STATUS_REVERSE:
            suggestion_parts.append("无需处理")
        rows.append(
            [
                str(question_num),
                question_type_label(plan.question_type),
                status_label_for_plan(plan),
                " / ".join(list(plan.column_headers or [])),
                "\n".join(detail_parts) or "无",
                "\n".join(suggestion_parts) or "无",
            ]
        )

    for issue in list(issues_by_question.get(0, [])):
        rows.append(
            [
                "全局",
                str(issue.category or "全局"),
                "不支持",
                "无",
                str(issue.reason or ""),
                str(issue.suggestion or ""),
            ]
        )
    return rows


def iter_supported_drop_paths(urls: Iterable[Any]) -> list[str]:
    paths: list[str] = []
    for url in urls:
        local_file = str(url.toLocalFile() or "").strip()
        if is_supported_excel_path(local_file):
            paths.append(local_file)
    return paths
