from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any, cast

from surveycore.core.persona.context import record_answer
from surveycore.core.questions.distribution import record_pending_distribution_choice
from surveycore.providers.answering import AnswerAction
from surveycore.providers.answering.recording import record_answer_action
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.ai.batch_models import (
    AIBatchItem,
    AIBatchResult,
    AIPrefillSummary,
    PendingAIAnswer,
    ResolvedAIAnswer,
)
from software.core.ai.runtime import (
    AIErrorKind,
    AIRuntimeError,
    build_ai_option_fill_prompt,
    build_ai_question_prompt,
    is_pending_ai_answer,
)
from software.core.task import ExecutionState
from software.integrations.ai.client import agenerate_answer
from software.integrations.ai.errors import AIConfigurationError
from software.integrations.ai.settings import (
    QUESTION_TYPE_FILL,
    QUESTION_TYPE_MULTI,
)

_PROVIDER_BATCH_MAX_CONCURRENCY = 4


def record_ai_aware_answer_action(
    ctx: ExecutionState, action: AnswerAction, thread_name: str
) -> None:
    values = list(action.text_values or ()) + [value for _, value in action.option_fill_texts]
    if any(is_pending_ai_answer(value) for value in values):
        action = replace(action, pending_distribution_choices=())
    record_answer_action(
        ctx,
        action,
        record_answer_fn=record_answer,
        record_pending_distribution_choice_fn=record_pending_distribution_choice,
        default_fill_text="",
        thread_name=thread_name,
    )


async def _generate_batch_answer(
    item: AIBatchItem,
    ctx: ExecutionState,
    *,
    validate: Any = None,
) -> Any:
    last_error: Exception | None = None
    for attempt in range(1, 5):
        try:
            answer = await agenerate_answer(
                item.question_content,
                question_type=item.question_type,
                blank_count=item.blank_count,
                ctx=ctx,
            )
            return validate(answer) if validate is not None else answer
        except Exception as exc:
            last_error = exc
            if isinstance(exc, AIRuntimeError) and not exc.retryable:
                raise
            if isinstance(exc, AIConfigurationError):
                raise AIRuntimeError(
                    f"AI 配置错误：{exc}",
                    kind=AIErrorKind.CONFIGURATION,
                    retryable=False,
                ) from exc
            if attempt >= 4:
                raise AIRuntimeError(
                    f"AI 调用失败：{exc}",
                    kind=(exc.kind if isinstance(exc, AIRuntimeError) else AIErrorKind.UNKNOWN),
                ) from exc
            await asyncio.sleep(0.4)
    raise AIRuntimeError("AI 调用失败：未知错误") from last_error


def _question_type_for_blank_count(blank_count: int) -> str:
    return QUESTION_TYPE_MULTI if int(blank_count or 0) > 1 else QUESTION_TYPE_FILL


def _question_map(questions: Iterable[SurveyQuestionMeta]) -> dict[int, SurveyQuestionMeta]:
    result: dict[int, SurveyQuestionMeta] = {}
    for question in list(questions or []):
        question_num = int(getattr(question, "num", 0) or 0)
        if question_num > 0:
            result[question_num] = question
    return result


def _build_ai_batch_items_for_actions(
    questions: Iterable[SurveyQuestionMeta],
    actions: Sequence[AnswerAction],
) -> tuple[list[AIBatchItem], dict[str, int], dict[str, tuple[int, int]]]:
    items: list[AIBatchItem] = []
    item_question_map: dict[str, int] = {}
    item_option_fill_map: dict[str, tuple[int, int]] = {}
    question_by_num = _question_map(questions)

    for action in list(actions or []):
        question_num = int(getattr(action, "question_num", 0) or 0)
        if question_num <= 0:
            continue
        question = question_by_num.get(question_num)
        if question is None:
            continue

        pending_answers = [value for value in action.text_values if is_pending_ai_answer(value)]
        if pending_answers:
            blank_count = len(tuple(action.text_values or ()))
            question_content = build_ai_question_prompt(
                str(getattr(question, "title", "") or ""),
                description=str(getattr(question, "description", "") or ""),
                question_number=question_num,
            )
            if question_content:
                pending = cast(PendingAIAnswer, pending_answers[0])
                item_id = pending.item_id
                items.append(
                    AIBatchItem(
                        item_id=item_id,
                        question_type=_question_type_for_blank_count(blank_count),
                        question_content=question_content,
                        blank_count=blank_count if blank_count > 1 else None,
                    )
                )
                item_question_map[item_id] = question_num

        option_texts = [
            str(item or "").strip() for item in list(getattr(question, "option_texts", []) or [])
        ]
        for option_index, fill_value in tuple(action.option_fill_texts or ()):
            if not is_pending_ai_answer(fill_value):
                continue
            pending_fill = cast(PendingAIAnswer, fill_value)
            normalized_option_index = int(option_index)
            option_prompt = build_ai_option_fill_prompt(
                question_title=str(getattr(question, "title", "") or ""),
                question_number=question_num,
                option_text=option_texts[normalized_option_index]
                if normalized_option_index < len(option_texts)
                else "",
            )
            option_item_id = pending_fill.item_id
            items.append(
                AIBatchItem(
                    item_id=option_item_id,
                    question_type=QUESTION_TYPE_FILL,
                    question_content=option_prompt,
                )
            )
            item_option_fill_map[option_item_id] = (question_num, normalized_option_index)
    return items, item_question_map, item_option_fill_map


def _resolved_answers_by_question_num(
    result: AIBatchResult,
    item_question_map: dict[str, int],
) -> dict[int, tuple[str, ...]]:
    resolved: dict[int, tuple[str, ...]] = {}
    for item_id, answers in dict(result.completed or {}).items():
        question_num = item_question_map.get(item_id)
        if question_num is None:
            continue
        normalized = tuple(
            str(item or "").strip() for item in answers.values if str(item or "").strip()
        )
        if normalized:
            resolved[int(question_num)] = normalized
    return resolved


def _resolved_option_fill_answers(
    result: AIBatchResult,
    item_option_fill_map: dict[str, tuple[int, int]],
) -> dict[tuple[int, int], str]:
    resolved: dict[tuple[int, int], str] = {}
    for item_id, answers in dict(result.completed or {}).items():
        option_key = item_option_fill_map.get(item_id)
        if option_key is None:
            continue
        normalized_answers = [
            str(item or "").strip() for item in answers.values if str(item or "").strip()
        ]
        if normalized_answers:
            resolved[option_key] = normalized_answers[0]
    return resolved


def _raise_prefill_incomplete_error(
    result: AIBatchResult,
    item_question_map: dict[str, int],
    item_option_fill_map: dict[str, tuple[int, int]],
) -> None:
    failed_labels: list[str] = []

    first_failure: Exception | None = None
    for item_id, error in dict(result.failed or {}).items():
        if first_failure is None:
            first_failure = error
        detail = str(error or "AI 调用失败")
        question_num = item_question_map.get(item_id)
        option_key = item_option_fill_map.get(item_id)
        if question_num is not None:
            failed_labels.append(f"第{int(question_num)}题：{detail}")
            continue
        if option_key is not None:
            failed_labels.append(f"第{int(option_key[0])}题选项{int(option_key[1]) + 1}：{detail}")
            continue
        failed_labels.append(f"{item_id}：{detail}")

    parts: list[str] = []
    if failed_labels:
        parts.append("失败：" + "；".join(failed_labels[:5]))
    detail = "；".join(parts) if parts else "存在未完成题目"
    kind = first_failure.kind if isinstance(first_failure, AIRuntimeError) else AIErrorKind.UNKNOWN
    failure = AIRuntimeError(
        f"AI 批量预取未完成，已停止本轮提交：{detail}",
        kind=kind,
    )
    if first_failure is not None:
        raise failure from first_failure
    raise failure


def _normalize_provider_item_answers(item: AIBatchItem, raw_answer: Any) -> list[str]:
    if item.question_type == QUESTION_TYPE_MULTI:
        if isinstance(raw_answer, list):
            answers = [str(value or "").strip() for value in raw_answer]
        else:
            try:
                decoded = json.loads(str(raw_answer or ""))
            except json.JSONDecodeError as exc:
                raise AIRuntimeError(
                    "多空答案必须是 JSON 字符串数组",
                    kind=AIErrorKind.RESPONSE,
                    retryable=True,
                ) from exc
            if not isinstance(decoded, list):
                raise AIRuntimeError(
                    "多空答案必须是 JSON 字符串数组",
                    kind=AIErrorKind.RESPONSE,
                    retryable=True,
                )
            answers = [str(value or "").strip() for value in decoded]
        answers = [value for value in answers if value]
        expected = int(item.blank_count or 0)
        if expected > 0 and len(answers) != expected:
            raise AIRuntimeError(
                f"期望 {expected} 个答案，实际返回 {len(answers)} 个",
                kind=AIErrorKind.RESPONSE,
                retryable=True,
            )
        if not answers:
            raise AIRuntimeError("AI 未返回有效答案", kind=AIErrorKind.RESPONSE, retryable=True)
        return answers

    answer = str(raw_answer or "").strip()
    if not answer:
        raise AIRuntimeError("AI 未返回有效答案", kind=AIErrorKind.RESPONSE, retryable=True)
    return [answer]


def resolve_ai_answer(item: PendingAIAnswer, raw_answer: Any) -> ResolvedAIAnswer:
    values = _normalize_provider_item_answers(
        AIBatchItem(
            item_id=item.item_id,
            question_type=_question_type_for_blank_count(item.expected_count),
            question_content="",
            blank_count=item.expected_count if item.expected_count > 1 else None,
        ),
        raw_answer,
    )
    return ResolvedAIAnswer(item_id=item.item_id, values=tuple(values))


async def _wait_provider_batch_result_async(
    items: Iterable[AIBatchItem],
    *,
    ctx: ExecutionState,
) -> AIBatchResult:
    normalized_items = list(items or [])
    completed: dict[str, ResolvedAIAnswer] = {}
    failed: dict[str, Exception] = {}
    semaphore = asyncio.Semaphore(_PROVIDER_BATCH_MAX_CONCURRENCY)

    async def _run_item(item: AIBatchItem) -> None:
        async with semaphore:
            try:
                pending = PendingAIAnswer(
                    item_id=item.item_id,
                    expected_count=int(item.blank_count or 1),
                )
                completed[item.item_id] = await _generate_batch_answer(
                    item,
                    ctx,
                    validate=lambda raw, answer=pending: resolve_ai_answer(answer, raw),
                )
            except Exception as exc:
                failed[item.item_id] = exc

    await asyncio.gather(*(_run_item(item) for item in normalized_items))
    return AIBatchResult(
        completed=completed,
        failed=failed,
    )


def _rebuild_selected_texts(
    action: AnswerAction,
    question: SurveyQuestionMeta | None,
    fill_map: dict[int, str],
) -> tuple[str, ...]:
    option_texts = [
        str(item or "").strip() for item in list(getattr(question, "option_texts", []) or [])
    ]
    existing = list(action.selected_texts or ())
    rebuilt: list[str] = []
    for position, option_index in enumerate(tuple(action.selected_indices or ())):
        normalized_index = int(option_index)
        base_text = option_texts[normalized_index] if normalized_index < len(option_texts) else ""
        if not base_text and position < len(existing):
            base_text = str(existing[position] or "").split(" / ", 1)[0].strip()
        fill_value = str(fill_map.get(normalized_index) or "").strip()
        if fill_value:
            rebuilt.append(f"{base_text} / {fill_value}" if base_text else fill_value)
        else:
            rebuilt.append(base_text)
    return tuple(rebuilt)


def _apply_prefilled_answers_to_actions(
    questions: Iterable[SurveyQuestionMeta],
    actions: Sequence[AnswerAction],
    resolved_answers: dict[int, tuple[str, ...]],
    resolved_option_fill_answers: dict[tuple[int, int], str],
) -> list[AnswerAction]:
    question_by_num = _question_map(questions)
    updated_actions: list[AnswerAction] = []
    for action in list(actions or []):
        question_num = int(getattr(action, "question_num", 0) or 0)
        updated_action = action

        if question_num in resolved_answers and any(
            is_pending_ai_answer(value) for value in tuple(action.text_values or ())
        ):
            updated_action = replace(
                updated_action,
                text_values=resolved_answers[question_num],
            )

        if tuple(updated_action.option_fill_texts or ()):
            fill_map: dict[int, str] = {}
            option_fill_texts: list[tuple[int, str]] = []
            changed = False
            for option_index, raw_value in tuple(updated_action.option_fill_texts or ()):
                normalized_option_index = int(option_index)
                if is_pending_ai_answer(raw_value):
                    normalized_value = str(
                        resolved_option_fill_answers.get(
                            (question_num, normalized_option_index), ""
                        )
                    ).strip()
                    changed = True
                else:
                    normalized_value = str(raw_value or "").strip()
                if normalized_value:
                    fill_map[normalized_option_index] = normalized_value
                    option_fill_texts.append((normalized_option_index, normalized_value))
            if changed:
                updated_action = replace(
                    updated_action,
                    option_fill_texts=tuple(option_fill_texts),
                    selected_texts=_rebuild_selected_texts(
                        updated_action,
                        question_by_num.get(question_num),
                        fill_map,
                    ),
                )

        updated_actions.append(updated_action)
    return updated_actions


async def prefill_ai_answers_for_questions(
    questions: Iterable[SurveyQuestionMeta],
    actions: list[AnswerAction],
    ctx: ExecutionState,
    *,
    thread_name: str = "",
) -> AIPrefillSummary:
    ctx.clear_ai_prefill_answers(thread_name)
    if not actions:
        return AIPrefillSummary()

    items, item_question_map, item_option_fill_map = _build_ai_batch_items_for_actions(
        questions, actions
    )
    if not items:
        return AIPrefillSummary()

    result = await _wait_provider_batch_result_async(items, ctx=ctx)
    if result.failed:
        _raise_prefill_incomplete_error(
            result,
            item_question_map,
            item_option_fill_map,
        )

    resolved_answers = _resolved_answers_by_question_num(result, item_question_map)
    resolved_option_fill_answers = _resolved_option_fill_answers(result, item_option_fill_map)
    ctx.set_ai_prefill_answers(thread_name, resolved_answers)
    ctx.set_ai_option_fill_prefill_answers(thread_name, resolved_option_fill_answers)
    actions[:] = _apply_prefilled_answers_to_actions(
        questions,
        actions,
        resolved_answers,
        resolved_option_fill_answers,
    )
    return AIPrefillSummary(
        requested=len(items),
        completed=len(result.completed),
        failed=len(result.failed),
    )


async def prefill_and_record_changes(
    questions: Iterable[SurveyQuestionMeta],
    actions: list[AnswerAction],
    ctx: ExecutionState,
    thread_name: str,
    prefill: Callable[..., Awaitable[AIPrefillSummary]],
) -> None:
    original_actions = {int(action.question_num or 0): action for action in actions}
    await prefill(
        questions,
        actions,
        ctx,
        thread_name=thread_name,
    )
    for action in actions:
        before = original_actions.get(int(action.question_num or 0))
        if before is not None and action != before:
            record_ai_aware_answer_action(ctx, action, thread_name)


def assert_no_ai_placeholders_in_actions(
    actions: Sequence[AnswerAction],
    *,
    provider_label: str = "问卷",
) -> None:
    question_nums: set[int] = set()
    for action in list(actions or []):
        values = list(action.text_values or ())
        values.extend(value for _, value in tuple(action.option_fill_texts or ()))
        values.extend(action.selected_texts or ())
        if any(is_pending_ai_answer(value) for value in values):
            question_num = int(getattr(action, "question_num", 0) or 0)
            if question_num > 0:
                question_nums.add(question_num)

    if question_nums:
        labels = "、".join(f"第{num}题" for num in sorted(question_nums)[:8])
        raise RuntimeError(f"{provider_label}存在未替换的 AI 占位符，已停止提交：{labels}")


__all__ = [
    "AIPrefillSummary",
    "assert_no_ai_placeholders_in_actions",
    "prefill_ai_answers_for_questions",
    "resolve_ai_answer",
]
