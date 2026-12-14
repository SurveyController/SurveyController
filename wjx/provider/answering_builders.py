from __future__ import annotations

from surveycore.core.psychometrics.joint_optimizer import CombinedPsychometricPlan
from surveycore.core.psychometrics.psychometric import DimensionPsychometricPlan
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
    _build_wjx_matrix_action,
    _build_wjx_order_action,
    _build_wjx_score_like_action,
    _build_wjx_slider_action,
    _resolve_runtime_option_texts,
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


async def _resolve_options(
    driver: object | None, question: SurveyQuestionMeta
) -> tuple[list[str], int]:
    option_texts = (
        (question.option_texts or [])
        if driver is None
        else await _resolve_runtime_option_texts(driver, question)
    )
    return option_texts, max(1, len(option_texts) or int(question.options or 0))


async def _build_wjx_choice_like(
    driver: object | None,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    is_dropdown: bool,
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction:
    option_texts, option_count = await _resolve_options(driver, question)
    reverse_fill = _resolve_reverse_fill_answer(ctx, int(question.num or 0), thread_name)
    forced_index = (
        _valid_forced_choice_index(reverse_fill.choice_index, option_count)
        if reverse_fill is not None and reverse_fill.kind == REVERSE_FILL_KIND_CHOICE
        else None
    )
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
    reverse_fill = _resolve_reverse_fill_answer(ctx, int(question.num or 0), thread_name)
    preset_values: list[str] | None = None
    if reverse_fill is not None and reverse_fill.kind == REVERSE_FILL_KIND_MULTI_TEXT:
        preset_values = [
            str(item or "").strip() or DEFAULT_FILL_TEXT
            for item in list(reverse_fill.text_values or [])
        ]
    elif reverse_fill is not None and reverse_fill.kind == REVERSE_FILL_KIND_TEXT:
        preset_values = [str(reverse_fill.text_value or "").strip() or DEFAULT_FILL_TEXT]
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
    driver: object | None,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction | None:
    option_texts, option_count = await _resolve_options(driver, question)
    reverse_fill = _resolve_reverse_fill_answer(ctx, int(question.num or 0), thread_name)
    forced_indices = (
        [reverse_fill.choice_index]
        if reverse_fill is not None
        and reverse_fill.kind == REVERSE_FILL_KIND_CHOICE
        and reverse_fill.choice_index is not None
        else None
    )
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
    driver: object | None,
    question: SurveyQuestionMeta,
    ctx: ExecutionState,
    *,
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction | None:
    q_num = int(question.num or 0)
    config_entry = ctx.config.question_config_index_map.get(q_num)
    if not config_entry:
        return None
    entry_type, config_index = config_entry
    runtime_type = "dropdown" if entry_type == "multilevel_dropdown" else entry_type
    if ctx.config.reverse_fill_spec is not None:
        reverse_fill = ctx.get_reverse_fill_answer(q_num, thread_name or None)
        if reverse_fill is not None:
            return multilevel_answer_action(
                build_reverse_fill_action(reverse_fill, question, runtime_type), question
            )
    if runtime_type in {"single", "dropdown"}:
        return await _build_wjx_choice_like(
            driver,
            question,
            config_index,
            ctx,
            is_dropdown=runtime_type == "dropdown",
            psycho_plan=psycho_plan,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
        )
    if runtime_type == "multiple":
        return await _build_wjx_multiple_action(
            driver,
            question,
            config_index,
            ctx,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
        )
    if runtime_type in {"text", "multi_text"}:
        return await _build_wjx_text_action(
            question,
            config_index,
            ctx,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
        )
    if runtime_type == "matrix":
        return await _build_wjx_matrix_action(
            question, config_index, ctx, psycho_plan=psycho_plan, thread_name=thread_name
        )
    if runtime_type in {"scale", "score"}:
        return await _build_wjx_score_like_action(
            driver,
            question,
            config_index,
            ctx,
            psycho_plan=psycho_plan,
            answer_type=runtime_type,
            thread_name=thread_name,
        )
    if runtime_type == "slider":
        return await _build_wjx_slider_action(question, config_index, ctx)
    if runtime_type == "order":
        return await _build_wjx_order_action(driver, question)
    return None
