from __future__ import annotations

from surveycore.core.psychometrics.joint_optimizer import CombinedPsychometricPlan
from surveycore.core.psychometrics.psychometric import DimensionPsychometricPlan
from surveycore.core.questions.tendency import get_tendency_index
from surveycore.core.questions.utils import weighted_index
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.tencent.provider.answering_builders import (
    _build_qq_matrix_action,
    _build_qq_score_like_action,
)

from software.core.ai.runtime import agenerate_ai_answer
from software.core.questions.text_values import resolve_option_fill_text_from_config
from software.core.task import ExecutionState
from software.providers.answering_builders import (
    build_multiple_action,
    build_single_like_action,
    build_text_action,
)

_REQUIRED_CONFIG_FIELDS = {
    "single": ("single_prob", "single_option_fill_texts"),
    "multiple": ("multiple_prob", "multiple_option_fill_texts"),
    "dropdown": ("droplist_prob", "droplist_option_fill_texts"),
    "text": ("texts", "texts_prob", "text_ai_flags"),
    "multi_text": ("texts", "texts_prob", "text_ai_flags"),
    "scale": ("scale_prob",),
    "score": ("scale_prob",),
    "matrix": ("matrix_prob",),
}


async def build_answer_action(
    driver: object | None,
    question: SurveyQuestionMeta,
    ctx: ExecutionState,
    *,
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
) -> AnswerAction | None:
    question_id = str(getattr(question, "provider_question_id", "") or "").strip()
    config_entry = ctx.config.question_config_index_map.get(int(question.num or 0))
    if not question_id or not config_entry:
        return None
    entry_type, config_index = config_entry
    required = _REQUIRED_CONFIG_FIELDS.get(entry_type)
    if not required or not all(hasattr(ctx.config, field) for field in required):
        return None

    option_texts = list(question.option_texts or [])
    raw_option_count = len(option_texts) or int(question.options or 0)

    if entry_type in {"single", "dropdown"}:
        return (
            None
            if raw_option_count <= 0
            else await build_single_like_action(
                driver,
                question,
                config_index,
                ctx,
                is_dropdown=entry_type == "dropdown",
                option_texts=option_texts,
                option_count=max(1, raw_option_count),
                question_id=question_id,
                psycho_plan=psycho_plan,
                thread_name=thread_name,
                allow_ai_placeholder=allow_ai_placeholder,
                weighted_index_fn=weighted_index,
                tendency_index_fn=get_tendency_index,
                resolve_fill_fn=resolve_option_fill_text_from_config,
            )
        )
    if entry_type == "multiple":
        return (
            None
            if raw_option_count <= 0
            else await build_multiple_action(
                driver,
                question,
                config_index,
                ctx,
                option_texts=option_texts,
                option_count=max(1, raw_option_count),
                question_id=question_id,
                use_constraints_helper=True,
                thread_name=thread_name,
                allow_ai_placeholder=allow_ai_placeholder,
                resolve_fill_fn=resolve_option_fill_text_from_config,
            )
        )
    if entry_type in {"text", "multi_text"}:
        return await build_text_action(
            question,
            config_index,
            ctx,
            provider_label="腾讯问卷",
            question_id=question_id,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
            ai_generate_fn=agenerate_ai_answer,
        )
    if entry_type in {"scale", "score"}:
        return await _build_qq_score_like_action(
            question, config_index, ctx, psycho_plan=psycho_plan
        )
    if entry_type == "matrix":
        return await _build_qq_matrix_action(question, config_index, ctx, psycho_plan=psycho_plan)
    return None
