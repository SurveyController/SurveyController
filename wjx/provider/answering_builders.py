from __future__ import annotations

from typing import Any

from surveycore.core.questions.tendency import get_tendency_index
from surveycore.core.questions.utils import weighted_index
from surveycore.core.reverse_fill.actions import build_reverse_fill_action
from surveycore.core.reverse_fill.runtime import resolve_current_reverse_fill_answer
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_KIND_CHOICE,
    REVERSE_FILL_KIND_MULTI_TEXT,
    REVERSE_FILL_KIND_TEXT,
)
from surveycore.providers.answering import AnswerAction
from surveycore.providers.answering.selection import (
    valid_forced_choice_index as _valid_forced_choice_index,
)
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.wjx.provider.answering_builders import (
    _build_wjx_matrix_action as _build_wjx_matrix_action,
)
from surveycore.wjx.provider.answering_builders import (
    _build_wjx_order_action as _build_wjx_order_action,
)
from surveycore.wjx.provider.answering_builders import (
    _build_wjx_score_like_action as _build_wjx_score_like_action,
)
from surveycore.wjx.provider.answering_builders import (
    _build_wjx_slider_action as _build_wjx_slider_action,
)
from surveycore.wjx.provider.answering_builders import (
    _resolve_runtime_option_texts as _resolve_runtime_option_texts,
)
from surveycore.wjx.provider.multilevel import multilevel_answer_action

from software.core.ai.runtime import agenerate_ai_answer
from software.core.questions.text_values import resolve_option_fill_text_from_config
from software.core.reverse_fill.intent import ReverseFillIntent
from software.core.task import ExecutionState
from software.core.text_constants import DEFAULT_FILL_TEXT
from software.providers.answering_builders import (
    build_multiple_action,
    build_single_like_action,
    build_text_action,
)


def _resolve_reverse_fill_answer(ctx: ExecutionState, question_num: int, thread_name: str):
    intent_by_question = getattr(ctx.config, "reverse_fill_intent_by_question", None)
    if not intent_by_question:
        return None
    intent = str(intent_by_question.get(question_num, "use_configured_answer"))
    if intent == ReverseFillIntent.BLOCK.value:
        raise RuntimeError(f"第{question_num}题的反填策略禁止生成答案")
    if intent != ReverseFillIntent.USE_SAMPLE.value:
        return None
    return resolve_current_reverse_fill_answer(ctx, question_num, thread_name=thread_name)


async def _build_wjx_choice_like(
    driver: Any,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    is_dropdown: bool,
    psycho_plan: Any | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction:
    current = int(question.num or 0)
    option_texts = (
        (question.option_texts or [])
        if driver is None
        else await _resolve_runtime_option_texts(driver, question)
    )
    option_count = max(1, len(option_texts) or int(question.options or 0))
    reverse_fill_answer = _resolve_reverse_fill_answer(ctx, current, thread_name)
    forced_index: int | None = None
    if reverse_fill_answer is not None and reverse_fill_answer.kind == REVERSE_FILL_KIND_CHOICE:
        forced_index = _valid_forced_choice_index(reverse_fill_answer.choice_index, option_count)
    if forced_index is None:
        forced_index = _valid_forced_choice_index(question.forced_option_index, option_count)
    action = await build_single_like_action(
        driver,
        question,
        config_index,
        ctx,
        is_dropdown=is_dropdown,
        option_texts=option_texts,
        option_count=option_count,
        forced_index=forced_index,
        psycho_plan=psycho_plan,
        thread_name=thread_name,
        allow_ai_placeholder=allow_ai_placeholder,
        weighted_index_fn=weighted_index,
        tendency_index_fn=get_tendency_index,
        resolve_fill_fn=resolve_option_fill_text_from_config,
    )
    return multilevel_answer_action(action, question) if is_dropdown else action


async def _build_wjx_text_action(
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction:
    current = int(question.num or 0)
    reverse_fill_answer = _resolve_reverse_fill_answer(ctx, current, thread_name)
    preset_values: list[Any] | None = None
    if reverse_fill_answer is not None and reverse_fill_answer.kind == REVERSE_FILL_KIND_MULTI_TEXT:
        preset_values = [
            str(item or "").strip() or DEFAULT_FILL_TEXT
            for item in list(reverse_fill_answer.text_values or [])
        ]
    elif reverse_fill_answer is not None and reverse_fill_answer.kind == REVERSE_FILL_KIND_TEXT:
        preset_values = [str(reverse_fill_answer.text_value or "").strip() or DEFAULT_FILL_TEXT]
    return await build_text_action(
        question,
        config_index,
        ctx,
        provider_label="问卷星",
        preset_values=preset_values,
        thread_name=thread_name,
        allow_ai_placeholder=allow_ai_placeholder,
        ai_generate_fn=agenerate_ai_answer,
    )


async def _build_wjx_multiple_action(
    driver: Any,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction | None:
    current = int(question.num or 0)
    option_texts = (
        (question.option_texts or [])
        if driver is None
        else await _resolve_runtime_option_texts(driver, question)
    )
    option_count = max(1, len(option_texts) or int(question.options or 0))
    reverse_fill_answer = _resolve_reverse_fill_answer(ctx, current, thread_name)
    forced_indices = None
    if (
        reverse_fill_answer is not None
        and reverse_fill_answer.kind == REVERSE_FILL_KIND_CHOICE
        and reverse_fill_answer.choice_index is not None
    ):
        forced_indices = [reverse_fill_answer.choice_index]
    return await build_multiple_action(
        driver,
        question,
        config_index,
        ctx,
        option_texts=option_texts,
        option_count=option_count,
        forced_indices=forced_indices,
        thread_name=thread_name,
        allow_ai_placeholder=allow_ai_placeholder,
        resolve_fill_fn=resolve_option_fill_text_from_config,
    )


async def build_answer_action(
    driver: Any,
    question: SurveyQuestionMeta,
    ctx: ExecutionState,
    *,
    psycho_plan: Any | None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction | None:
    q_num = int(question.num or 0)
    config_entry = ctx.config.question_config_index_map.get(q_num)
    if not config_entry:
        return None
    entry_type, config_index = config_entry
    runtime_entry_type = "dropdown" if entry_type == "multilevel_dropdown" else entry_type
    if ctx.config.reverse_fill_spec is not None:
        reverse_fill_answer = ctx.get_reverse_fill_answer(q_num, thread_name or None)
        if reverse_fill_answer is not None:
            return multilevel_answer_action(
                build_reverse_fill_action(reverse_fill_answer, question, runtime_entry_type),
                question,
            )
    if runtime_entry_type in {"single", "dropdown"}:
        return await _build_wjx_choice_like(
            driver,
            question,
            config_index,
            ctx,
            is_dropdown=runtime_entry_type == "dropdown",
            psycho_plan=psycho_plan,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
        )
    if runtime_entry_type == "multiple":
        return await _build_wjx_multiple_action(
            driver,
            question,
            config_index,
            ctx,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
        )
    if runtime_entry_type in {"text", "multi_text"}:
        return await _build_wjx_text_action(
            question,
            config_index,
            ctx,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
        )
    if runtime_entry_type == "matrix":
        return await _build_wjx_matrix_action(
            question, config_index, ctx, psycho_plan=psycho_plan, thread_name=thread_name
        )
    if runtime_entry_type in {"scale", "score"}:
        return await _build_wjx_score_like_action(
            driver,
            question,
            config_index,
            ctx,
            psycho_plan=psycho_plan,
            answer_type=runtime_entry_type,
            thread_name=thread_name,
        )
    if runtime_entry_type == "slider":
        return await _build_wjx_slider_action(question, config_index, ctx)
    if runtime_entry_type == "order":
        return await _build_wjx_order_action(driver, question)
    return None
