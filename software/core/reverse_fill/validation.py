from __future__ import annotations

import copy
import os
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from surveycore.core.questions.default_builder import build_default_question_entries
from surveycore.core.questions.schema import QuestionEntry, _infer_option_count
from surveycore.core.questions.validation import validate_question_config
from surveycore.core.reverse_fill.actions import build_reverse_fill_action
from surveycore.core.reverse_fill.parser import (
    infer_reverse_fill_question_type,
    parse_choice_answer,
    parse_matrix_answer,
    parse_multi_text_answer,
    parse_multiple_row_answer,
    parse_text_answer,
    resolve_ordered_columns,
    resolve_question_entry,
    supports_reverse_fill_runtime,
)
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_STATUS_BLOCKED,
    REVERSE_FILL_STATUS_FALLBACK,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillIssue,
    ReverseFillQuestionPlan,
    ReverseFillSampleRow,
    ReverseFillSpec,
    reverse_fill_format_label,
)
from surveycore.io.spreadsheets.wjx_excel import load_wjx_excel_export
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_meta

from software.core.config.schema import RuntimeConfig
from software.providers.common import SURVEY_PROVIDER_WJX, normalize_survey_provider


class ReverseFillValidationCancelled(RuntimeError):
    pass


ProgressCallback = Callable[[str, int, int], None]
CancellationCheck = Callable[[], bool]

_COMPARE_FIELDS = (
    "question_type",
    "probabilities",
    "texts",
    "rows",
    "option_count",
    "distribution_mode",
    "custom_weights",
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
    "dimension",
    "psycho_bias",
)


def _check_cancelled(cancel_check: CancellationCheck | None) -> None:
    if cancel_check is not None and cancel_check():
        raise ReverseFillValidationCancelled("反填预检已取消")


def _column_headers(columns: list[Any]) -> list[str]:
    return [
        header
        for column in list(columns or [])
        if (header := str(getattr(column, "header", "") or "").strip())
    ]


def _regular_config_ready(
    entry: QuestionEntry | None, info: SurveyQuestionMeta | dict[str, Any], expected_type: str
) -> bool:
    if entry is None:
        return False
    if str(getattr(entry, "question_type", "") or "").strip() != str(expected_type or "").strip():
        return False
    return (
        validate_question_config([copy.deepcopy(entry)], [ensure_survey_question_meta(info)])
        is None
    )


def _question_issue(
    *,
    question_num: int,
    title: str,
    category: str,
    reason: str,
    fallback_ready: bool,
    sample_rows: list[int] | None = None,
    suggestion: str | None = None,
    severity: str | None = None,
) -> ReverseFillIssue:
    resolved_suggestion = str(suggestion or "").strip() or (
        "已回退到当前题目的常规配置，可继续运行"
        if fallback_ready
        else "请先打开配置向导，把这题的常规配置补齐后再启动"
    )
    resolved_severity = str(severity or "").strip().lower() or (
        "warn" if fallback_ready else "block"
    )
    return ReverseFillIssue(
        question_num=question_num,
        title=title,
        severity=resolved_severity,
        category=category,
        reason=reason,
        suggestion=resolved_suggestion,
        sample_rows=list(sample_rows or []),
    )


def _build_question_plan(
    *,
    question_num: int,
    title: str,
    question_type: str,
    status: str,
    columns: list[Any],
    detail: str,
    fallback_ready: bool,
    fallback_resolved: bool = False,
) -> ReverseFillQuestionPlan:
    return ReverseFillQuestionPlan(
        question_num=question_num,
        title=title,
        question_type=question_type,
        status=status,
        column_headers=_column_headers(columns),
        detail=detail,
        fallback_ready=bool(fallback_ready),
        fallback_resolved=bool(fallback_resolved),
    )


def _entry_differs_from_default(
    entry: QuestionEntry | None, default_entry: QuestionEntry | None
) -> bool:
    if entry is None or default_entry is None:
        return False
    for field_name in _COMPARE_FIELDS:
        left = copy.deepcopy(getattr(entry, field_name, None))
        right = copy.deepcopy(getattr(default_entry, field_name, None))
        if field_name == "option_count":
            left = int(left or _infer_option_count(entry) or 0)
            right = int(right or _infer_option_count(default_entry) or 0)
        elif field_name == "fillable_option_indices":
            left = list(left or [])
            right = list(right or [])
        if left != right:
            return True
    return False


def _parse_row_answer(
    *,
    question_num: int,
    question_type: str,
    ordered_columns: list[Any],
    raw_row: Any,
    export_format: str,
    info: SurveyQuestionMeta,
) -> Any:
    option_texts = list(info.option_texts or [])
    if question_type in {"single", "dropdown", "scale", "score"}:
        return parse_choice_answer(
            question_num=question_num,
            question_type=question_type,
            raw_value=(raw_row.values_by_column or {}).get(int(ordered_columns[0].column_index)),
            export_format=export_format,
            option_texts=option_texts,
        )
    if question_type == "multiple":
        answer = parse_multiple_row_answer(
            question_num=question_num,
            ordered_columns=ordered_columns,
            raw_row=raw_row,
            export_format=export_format,
            option_texts=option_texts,
        )
        if answer is not None:
            build_reverse_fill_action(answer, info, question_type)
        return answer
    if question_type == "text":
        return parse_text_answer(
            question_num=question_num,
            raw_value=(raw_row.values_by_column or {}).get(int(ordered_columns[0].column_index)),
        )
    if question_type == "multi_text":
        return parse_multi_text_answer(
            question_num=question_num,
            ordered_columns=ordered_columns,
            raw_row=raw_row,
        )
    if question_type == "matrix":
        return parse_matrix_answer(
            question_num=question_num,
            ordered_columns=ordered_columns,
            raw_row=raw_row,
            export_format=export_format,
            option_texts=option_texts,
        )
    return None


def _validate_question(
    info: SurveyQuestionMeta,
    question_num: int,
    question_entries: list[QuestionEntry],
    default_entry_by_num: dict[int, QuestionEntry],
    question_columns: Mapping[int, Sequence[Any]],
    export_format: str,
    selected_rows: Sequence[Any],
    answers_by_row: dict[int, dict[int, Any]],
    issues: list[ReverseFillIssue],
    question_plans: list[ReverseFillQuestionPlan],
    _emit_progress: ProgressCallback,
    cancellation_check: CancellationCheck | None,
    row_progress_interval: int,
) -> None:
    title = str(info.title or f"第{question_num}题").strip()
    entry = resolve_question_entry(info, question_entries)
    question_type = infer_reverse_fill_question_type(info, entry)
    columns = list((question_columns or {}).get(question_num) or [])
    fallback_ready = _regular_config_ready(entry, info, question_type)
    fallback_resolved = fallback_ready and _entry_differs_from_default(
        entry, default_entry_by_num.get(question_num)
    )

    def _record_non_reverse(
        *,
        category: str,
        reason: str,
        use_fallback: bool,
        sample_rows: list[int] | None = None,
        suggestion: str | None = None,
        severity: str | None = None,
    ) -> None:
        issues.append(
            _question_issue(
                question_num=question_num,
                title=title,
                category=category,
                reason=reason,
                fallback_ready=use_fallback,
                sample_rows=sample_rows,
                suggestion=suggestion,
                severity=severity,
            )
        )
        question_plans.append(
            _build_question_plan(
                question_num=question_num,
                title=title,
                question_type=question_type,
                status=(
                    REVERSE_FILL_STATUS_FALLBACK if use_fallback else REVERSE_FILL_STATUS_BLOCKED
                ),
                columns=columns,
                detail=reason,
                fallback_ready=use_fallback,
                fallback_resolved=fallback_resolved if use_fallback else False,
            )
        )

    if bool(info.unsupported):
        _record_non_reverse(
            category="runtime_unsupported",
            reason=str(info.unsupported_reason or "当前程序暂不支持这道题").strip(),
            use_fallback=False,
            suggestion="这题不是反填没做，是程序本身还不能答，当前版本无法启动",
            severity="block",
        )
        return

    if question_type == "order":
        _record_non_reverse(
            category="auto_handled",
            reason="排序题目前不参与反填覆盖",
            use_fallback=False,
            suggestion="自动按常规逻辑处理（执行时自动随机排序）",
            severity="warn",
        )
        return

    ordered_columns = columns
    mapping_issue = None
    if not supports_reverse_fill_runtime(question_type, info):
        mapping_issue = ("unsupported_type", "当前题型或题目结构暂不支持反填")
    elif not columns:
        mapping_issue = ("mapping_missing", "Excel 中没有找到这道题对应的列")
    elif question_type in {"single", "dropdown", "scale", "score", "text"} and len(columns) != 1:
        mapping_issue = ("mapping_ambiguous", "这道题在 Excel 中对应了多列，无法确认唯一答案列")
    elif question_type == "matrix":
        row_texts = list(info.row_texts or [])
        if row_texts and len(columns) != len(row_texts):
            mapping_issue = (
                "mapping_mismatch",
                f"矩阵题解析出 {len(row_texts)} 行，但 Excel 里只有 {len(columns)} 列",
            )
        else:
            ordered_columns = resolve_ordered_columns(columns, row_texts)
    elif question_type == "multi_text":
        blank_labels = list(info.text_input_labels or [])
        if blank_labels and len(columns) != len(blank_labels):
            mapping_issue = (
                "mapping_mismatch",
                f"多项填空解析出 {len(blank_labels)} 个空，但 Excel 里只有 {len(columns)} 列",
            )
        else:
            ordered_columns = resolve_ordered_columns(columns, blank_labels)

    if mapping_issue is not None:
        _record_non_reverse(
            category=mapping_issue[0], reason=mapping_issue[1], use_fallback=fallback_ready
        )
        return

    parse_errors: list[int] = []
    _emit_progress("samples", 0, len(selected_rows))
    for row_index, raw_row in enumerate(selected_rows, start=1):
        _check_cancelled(cancellation_check)
        if row_index % row_progress_interval == 0 or row_index == len(selected_rows):
            _emit_progress("samples", row_index, len(selected_rows))
        try:
            answer = _parse_row_answer(
                question_num=question_num,
                question_type=question_type,
                ordered_columns=ordered_columns,
                raw_row=raw_row,
                export_format=export_format,
                info=info,
            )
            if answer is not None:
                answers_by_row[int(raw_row.data_row_number)][question_num] = answer
        except ValueError, TypeError, IndexError, KeyError, OverflowError:
            parse_errors.append(int(raw_row.data_row_number))
            break

    if parse_errors:
        if question_type == "multiple":
            reason = "多选题的选项列、0/1 标记或选择数量与问卷要求不匹配"
        elif question_type in {"single", "dropdown", "scale", "score", "matrix"}:
            reason = (
                "这道题在样本中出现了超范围序号或不支持的复合值"
                if export_format == REVERSE_FILL_FORMAT_WJX_SEQUENCE
                else "这道题在样本中出现了无法匹配选项的值或不支持的复合值"
            )
        else:
            reason = "这道题在样本中出现了无法稳定回放的值"
        _record_non_reverse(
            category="unsupported_value",
            reason=reason,
            use_fallback=fallback_ready,
            sample_rows=parse_errors[:3],
        )
        for row_answers in answers_by_row.values():
            _check_cancelled(cancellation_check)
            row_answers.pop(question_num, None)
        return

    question_plans.append(
        _build_question_plan(
            question_num=question_num,
            title=title,
            question_type=question_type,
            status=REVERSE_FILL_STATUS_REVERSE,
            columns=ordered_columns,
            detail=f"来源列：{' / '.join(_column_headers(ordered_columns))}",
            fallback_ready=False,
        )
    )


def build_reverse_fill_spec(
    *,
    source_path: str,
    survey_provider: str,
    questions_info: Sequence[SurveyQuestionMeta | dict[str, Any]],
    question_entries: list[QuestionEntry],
    selected_format: str = REVERSE_FILL_FORMAT_AUTO,
    start_row: int = 1,
    target_num: int = 0,
    progress_callback: ProgressCallback | None = None,
    cancellation_check: CancellationCheck | None = None,
) -> ReverseFillSpec:
    _check_cancelled(cancellation_check)
    if (
        normalize_survey_provider(survey_provider, default=SURVEY_PROVIDER_WJX)
        != SURVEY_PROVIDER_WJX
    ):
        raise ValueError("反填目前只支持问卷星")
    if not questions_info:
        raise ValueError("当前还没有解析出问卷题目，无法校验反填")

    normalized_questions_info = [
        ensure_survey_question_meta(raw_info, index=info_index)
        for info_index, raw_info in enumerate(list(questions_info or []), start=1)
        if isinstance(raw_info, (dict, SurveyQuestionMeta))
    ]
    default_entry_by_num = {
        int(getattr(entry, "question_num", 0) or 0): entry
        for entry in list(build_default_question_entries(normalized_questions_info) or [])
        if int(getattr(entry, "question_num", 0) or 0) > 0
    }

    def _emit_progress(stage: str, current: int, total: int) -> None:
        if progress_callback is not None:
            progress_callback(stage, current, total)

    _emit_progress("reading", 0, 0)
    _check_cancelled(cancellation_check)
    export = load_wjx_excel_export(source_path, preferred_format=selected_format)
    _check_cancelled(cancellation_check)
    normalized_start_row = max(1, int(start_row or 1))
    total_samples = int(export.total_data_rows or 0)
    available_rows = max(0, total_samples - normalized_start_row + 1)
    effective_target_num = max(0, int(target_num or 0)) or available_rows
    selected_rows = list(export.raw_rows or [])[normalized_start_row - 1 :]

    question_count = len(normalized_questions_info)
    _emit_progress("questions", 0, question_count)

    issues: list[ReverseFillIssue] = []
    question_plans: list[ReverseFillQuestionPlan] = []
    answers_by_row: dict[int, dict[int, Any]] = {}
    row_progress_interval = max(1, len(selected_rows) // 100)
    _emit_progress("preparing", 0, len(selected_rows))
    for row_index, row in enumerate(selected_rows, start=1):
        _check_cancelled(cancellation_check)
        answers_by_row[int(row.data_row_number)] = {}
        if row_index % row_progress_interval == 0 or row_index == len(selected_rows):
            _emit_progress("preparing", row_index, len(selected_rows))

    if available_rows <= 0:
        issues.append(
            ReverseFillIssue(
                question_num=0,
                title="样本总量",
                severity="block",
                category="sample_empty",
                reason=f"起始样本行设为 {normalized_start_row}，但 Excel 总共只有 {total_samples} 行数据，后面已经没有可反填的样本了",
                suggestion="请把起始样本行往前调，或更换包含更多数据的 Excel",
            )
        )
    elif target_num > 0 and target_num > available_rows:
        issues.append(
            ReverseFillIssue(
                question_num=0,
                title="样本总量",
                severity="block",
                category="sample_shortage",
                reason=f"目标份数为 {target_num}，但从起始样本行开始只剩 {available_rows} 行可用样本",
                suggestion="请降低目标份数，或把起始样本行往前调，或更换样本更多的 Excel",
            )
        )

    for info_index, info in enumerate(normalized_questions_info, start=1):
        _check_cancelled(cancellation_check)
        _emit_progress("questions", info_index, question_count)
        if bool(info.is_description):
            continue
        question_num = int(info.num or 0)
        if question_num <= 0:
            continue
        _validate_question(
            info,
            question_num,
            question_entries,
            default_entry_by_num,
            export.question_columns,
            export.selected_format,
            selected_rows,
            answers_by_row,
            issues,
            question_plans,
            _emit_progress,
            cancellation_check,
            row_progress_interval,
        )

    samples: list[ReverseFillSampleRow] = []
    _emit_progress("assembling", 0, len(selected_rows))
    for row_index, raw_row in enumerate(selected_rows, start=1):
        _check_cancelled(cancellation_check)
        samples.append(
            ReverseFillSampleRow(
                data_row_number=int(raw_row.data_row_number),
                worksheet_row_number=int(raw_row.worksheet_row_number),
                answers=dict(answers_by_row.get(int(raw_row.data_row_number)) or {}),
            )
        )
        if row_index % row_progress_interval == 0 or row_index == len(selected_rows):
            _emit_progress("assembling", row_index, len(selected_rows))

    _check_cancelled(cancellation_check)
    _emit_progress("complete", 1, 1)

    return ReverseFillSpec(
        source_path=os.path.abspath(str(source_path or "").strip()),
        selected_format=str(export.selected_format or REVERSE_FILL_FORMAT_AUTO),
        detected_format=str(
            export.detected_format or export.selected_format or REVERSE_FILL_FORMAT_AUTO
        ),
        start_row=normalized_start_row,
        total_samples=total_samples,
        available_samples=available_rows,
        target_num=effective_target_num,
        question_plans=question_plans,
        issues=issues,
        samples=samples,
    )


def format_reverse_fill_blocking_message(spec: ReverseFillSpec) -> str:
    blocking = list(spec.blocking_issues)
    if not blocking:
        return ""
    lines = [f"反填配置校验失败（{reverse_fill_format_label(spec.detected_format)}）："]
    for issue in blocking[:12]:
        prefix = "样本数量" if int(issue.question_num or 0) <= 0 else f"第 {issue.question_num} 题"
        lines.append(f"  - {prefix}：{issue.reason}")
        if issue.suggestion:
            lines.append(f"    {issue.suggestion}")
    if len(blocking) > 12:
        lines.append(f"  - 其余 {len(blocking) - 12} 个阻塞项已省略")
    return "\n".join(lines)


def build_enabled_reverse_fill_spec(
    config: RuntimeConfig,
    questions_info: list[SurveyQuestionMeta | dict[str, Any]],
    question_entries: list[QuestionEntry],
    *,
    progress_callback: ProgressCallback | None = None,
    cancellation_check: CancellationCheck | None = None,
) -> ReverseFillSpec | None:
    if not bool(getattr(config, "reverse_fill_enabled", False)):
        return None
    source_path = str(getattr(config, "reverse_fill_source_path", "") or "").strip()
    if not source_path:
        return None
    spec = build_reverse_fill_spec(
        source_path=source_path,
        survey_provider=str(
            getattr(config, "survey_provider", SURVEY_PROVIDER_WJX) or SURVEY_PROVIDER_WJX
        ),
        questions_info=list(questions_info or []),
        question_entries=list(question_entries or []),
        selected_format=str(
            getattr(config, "reverse_fill_format", REVERSE_FILL_FORMAT_AUTO)
            or REVERSE_FILL_FORMAT_AUTO
        ),
        start_row=max(1, int(getattr(config, "reverse_fill_start_row", 1) or 1)),
        target_num=max(0, int(getattr(config, "target", 0) or 0)),
        progress_callback=progress_callback,
        cancellation_check=cancellation_check,
    )
    if spec.blocking_issue_count > 0:
        raise ValueError(format_reverse_fill_blocking_message(spec))
    return spec
