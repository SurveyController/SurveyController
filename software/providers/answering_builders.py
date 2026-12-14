from __future__ import annotations

import math
import random
from collections.abc import Awaitable, Callable, Sequence
from typing import cast, overload

from surveycore.core.persona.context import apply_persona_boost
from surveycore.core.psychometrics.joint_optimizer import CombinedPsychometricPlan
from surveycore.core.psychometrics.psychometric import DimensionPsychometricPlan
from surveycore.core.questions.consistency import (
    apply_single_like_consistency,
    get_multiple_rule_constraint,
)
from surveycore.core.questions.distribution import resolve_distribution_probabilities
from surveycore.core.questions.strict_ratio import (
    enforce_reference_rank_order,
    is_strict_ratio_question,
    stochastic_round,
    weighted_sample_without_replacement,
)
from surveycore.core.questions.tendency import get_tendency_index
from surveycore.core.questions.utils import normalize_droplist_probs, weighted_index
from surveycore.models import OptionFillText
from surveycore.providers.answering import AnswerAction
from surveycore.providers.answering.option_fill import default_missing_option_fill
from surveycore.providers.answering.selection import (
    apply_multiple_constraints,
    coerce_positive_int,
    normalize_selected_indices,
    ordered_selected_indices,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.ai.batch_models import PendingAIAnswer
from software.core.ai.runtime import (
    AIRuntimeError,
    agenerate_ai_answer,
    build_pending_ai_option_fill_answer,
    build_pending_ai_text_answer,
)
from software.core.questions.text_values import (
    resolve_option_fill_text_from_config,
    resolve_text_values_from_config,
)
from software.core.task import ExecutionState
from software.core.text_constants import DEFAULT_FILL_TEXT


def _format_selected_text(selected_text: str, fill_value: str | None) -> str:
    return (
        f"{selected_text} / {fill_value}"
        if selected_text and fill_value
        else (fill_value or selected_text)
    )


@overload
def _seq_get[T](seq: Sequence[T] | None, index: int) -> T | None: ...


@overload
def _seq_get[T, D](seq: Sequence[T] | None, index: int, default: D) -> T | D: ...


def _seq_get[T, D](seq: Sequence[T] | None, index: int, default: D | None = None) -> T | D | None:
    return seq[index] if seq is not None and index < len(seq) else default


def _sanitize_prob(raw_prob: float | str) -> float:
    try:
        val = float(raw_prob)
    except Exception:
        return 0.0
    return 0.0 if (math.isnan(val) or math.isinf(val)) else max(0.0, min(100.0, val))


async def _resolve_option_fill(
    resolve_fill_fn: Callable[..., Awaitable[str | None]],
    fill_entries: Sequence[OptionFillText] | None,
    option_idx: int,
    *,
    driver: object | None,
    question: SurveyQuestionMeta,
    question_num: int,
    option_text: str,
    ctx: ExecutionState,
    thread_name: str,
    allow_ai_placeholder: bool,
) -> str | None:
    if fill_entries is None and resolve_fill_fn is resolve_option_fill_text_from_config:
        return None
    return await resolve_fill_fn(
        fill_entries,
        option_idx,
        driver=driver,
        question_title=str(question.title or ""),
        question_number=question_num,
        option_text=option_text,
        ctx=ctx,
        thread_name=thread_name,
        allow_ai_placeholder=allow_ai_placeholder,
        ai_placeholder_text=build_pending_ai_option_fill_answer(question_num, option_idx),
    )


async def build_single_like_action(
    driver: object | None,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    is_dropdown: bool,
    option_texts: list[str],
    option_count: int,
    forced_index: int | None = None,
    question_id: str = "",
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
    weighted_index_fn: Callable[[list[float]], int] = weighted_index,
    tendency_index_fn: Callable[..., int] = get_tendency_index,
    resolve_fill_fn: Callable[..., Awaitable[str | None]] = resolve_option_fill_text_from_config,
) -> AnswerAction:
    config = ctx.config
    current = int(question.num or 0)
    dimension = config.question_dimension_map.get(current)
    has_reliability = isinstance(dimension, str) and bool(dimension.strip())
    strict_ratio = False

    if forced_index is None:
        cache = ctx.app_config._normalized_single_prob_cache
        raw_prob = _seq_get(
            config.droplist_prob if is_dropdown else config.single_prob, config_index, -1
        )
        cache_key = (is_dropdown, config_index, option_count, id(raw_prob))
        cached = cache.get(cache_key)
        if cached is None:
            norm = normalize_droplist_probs(raw_prob, option_count)
            cached = (tuple(norm), len(norm) <= 1 or min(norm) == max(norm))
            cache[cache_key] = cached
        base_probs, is_uniform = cached
        probs = list(base_probs)
        strict_ratio = is_strict_ratio_question(ctx, current)
        if not strict_ratio:
            probs = apply_persona_boost(option_texts, probs)
            is_uniform = False
        if not is_dropdown and not has_reliability:
            probs = apply_single_like_consistency(probs, current)
            is_uniform = False
        if strict_ratio or has_reliability:
            ref = base_probs if is_uniform else list(probs)
            probs = resolve_distribution_probabilities(
                probs, option_count, ctx, current, psycho_plan=psycho_plan
            )
            if (not is_dropdown or strict_ratio) and not is_uniform:
                probs = enforce_reference_rank_order(probs, ref)
        selected_index = (
            tendency_index_fn(
                option_count,
                probs,
                dimension=dimension,
                psycho_plan=psycho_plan,
                question_index=current,
            )
            if has_reliability
            else weighted_index_fn(probs)
        )
    else:
        selected_index = forced_index

    selected_text = _seq_get(option_texts, selected_index, "")
    fill_entries = _seq_get(
        config.droplist_option_fill_texts if is_dropdown else config.single_option_fill_texts,
        config_index,
    )
    fill_value = await _resolve_option_fill(
        resolve_fill_fn,
        fill_entries,
        selected_index,
        driver=driver,
        question=question,
        question_num=current,
        option_text=selected_text,
        ctx=ctx,
        thread_name=thread_name,
        allow_ai_placeholder=allow_ai_placeholder,
    )
    if question.fillable_options:
        fill_value = default_missing_option_fill(question, selected_index, fill_value)
    return AnswerAction(
        question_num=current,
        question_id=question_id,
        kind="select" if is_dropdown else "choice",
        selected_indices=(selected_index,),
        option_fill_texts=((selected_index, fill_value),) if fill_value else (),
        selected_texts=(_format_selected_text(selected_text, fill_value),),
        record_type="dropdown" if is_dropdown else "single",
        pending_distribution_choices=(
            ((selected_index, option_count, None),)
            if forced_index is None and (strict_ratio or has_reliability)
            else ()
        ),
        input_type="" if is_dropdown else "radio",
    )


async def build_text_action(
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    provider_label: str,
    question_id: str = "",
    preset_values: list[str] | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
    ai_generate_fn: Callable[..., Awaitable[str | list[str]]] = agenerate_ai_answer,
) -> AnswerAction:
    config = ctx.config
    current = int(question.num or 0)
    blank_count = max(1, int(getattr(question, "text_inputs", 1) or 1))
    text_values: Sequence[str | PendingAIAnswer]

    if preset_values is not None:
        text_values = list(preset_values)
    elif bool(_seq_get(config.text_ai_flags, config_index, False)):
        if cached := ctx.get_ai_prefill_answer(thread_name, current):
            text_values = [str(item or "").strip() or DEFAULT_FILL_TEXT for item in cached]
        elif allow_ai_placeholder:
            text_values = [build_pending_ai_text_answer(current, i) for i in range(blank_count)]
        else:
            try:
                generated = await ai_generate_fn(
                    str(question.title or ""),
                    question_type="multi_fill_blank" if blank_count > 1 else "fill_blank",
                    blank_count=blank_count,
                    description=str(question.description or ""),
                    question_number=current,
                    ctx=ctx,
                )
            except AIRuntimeError as exc:
                raise AIRuntimeError(f"{provider_label}第{current}题 AI 生成失败：{exc}") from exc
            items = list(generated or []) if isinstance(generated, list) else [generated]
            text_values = [str(item or "").strip() or DEFAULT_FILL_TEXT for item in items]
    else:
        text_values = resolve_text_values_from_config(
            _seq_get(config.texts, config_index, [DEFAULT_FILL_TEXT]),
            _seq_get(config.texts_prob, config_index, [1.0]),
            blank_count=blank_count,
            entry_type=str(
                _seq_get(getattr(config, "text_entry_types", None), config_index, "text")
            ),
            blank_modes=_seq_get(getattr(config, "multi_text_blank_modes", None), config_index, []),
            blank_int_ranges=_seq_get(
                getattr(config, "multi_text_blank_int_ranges", None), config_index, []
            ),
        )

    text_values = text_values or [DEFAULT_FILL_TEXT]
    if len(text_values) < blank_count:
        text_values = [*text_values, *([text_values[-1]] * (blank_count - len(text_values)))]
    return AnswerAction(
        question_num=current,
        question_id=question_id,
        kind="text",
        text_values=cast(
            tuple[str, ...],
            tuple(
                item if not isinstance(item, str) else str(item or "").strip() or DEFAULT_FILL_TEXT
                for item in text_values[:blank_count]
            ),
        ),
        record_type="text",
    )


async def build_multiple_action(
    driver: object | None,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    option_texts: list[str],
    option_count: int,
    question_id: str = "",
    forced_indices: Sequence[int] | None = None,
    use_constraints_helper: bool = False,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
    resolve_fill_fn: Callable[..., Awaitable[str | None]] = resolve_option_fill_text_from_config,
) -> AnswerAction | None:
    config = ctx.config
    current = int(question.num or 0)
    normalize_fn = (
        normalize_selected_indices if use_constraints_helper else ordered_selected_indices
    )
    max_allowed = max(
        1,
        min(
            coerce_positive_int(question.multi_max_limit, option_count) or option_count,
            option_count,
        ),
    )
    min_required = min(
        max(1, min(coerce_positive_int(question.multi_min_limit, 1), option_count)), max_allowed
    )
    must_select, must_not_select, _ = get_multiple_rule_constraint(current, option_count)
    required_indices = normalize_fn(sorted(must_select or []), option_count)
    blocked_indices = normalize_fn(sorted(must_not_select or []), option_count)

    async def _finalize(selected_indices: Sequence[int]) -> AnswerAction | None:
        selected = normalize_fn(list(selected_indices), option_count)
        if not selected:
            return None
        fill_entries = _seq_get(config.multiple_option_fill_texts, config_index)
        fill_texts: list[tuple[int, str]] = []
        selected_texts: list[str] = []
        for idx in selected:
            text = _seq_get(option_texts, idx, "")
            fill_val = default_missing_option_fill(
                question,
                idx,
                await _resolve_option_fill(
                    resolve_fill_fn,
                    fill_entries,
                    idx,
                    driver=driver,
                    question=question,
                    question_num=current,
                    option_text=text,
                    ctx=ctx,
                    thread_name=thread_name,
                    allow_ai_placeholder=allow_ai_placeholder,
                ),
            )
            if fill_val:
                fill_texts.append((idx, fill_val))
                text = _format_selected_text(text, fill_val)
            selected_texts.append(text)
        return AnswerAction(
            question_num=current,
            question_id=question_id,
            kind="choice",
            input_type="checkbox",
            selected_indices=tuple(selected),
            option_fill_texts=tuple(fill_texts),
            selected_texts=tuple(selected_texts),
            record_type="multiple",
        )

    if forced_indices is not None:
        return await _finalize(forced_indices)

    selection_probs = _seq_get(config.multiple_prob, config_index, [50.0] * option_count)
    if selection_probs == -1 or (
        isinstance(selection_probs, list) and len(selection_probs) == 1 and selection_probs[0] == -1
    ):
        pool = [
            i for i in range(option_count) if i not in blocked_indices and i not in required_indices
        ]
        max_total = min(max_allowed, len(required_indices) + len(pool))
        min_total = min(max(min_required, len(required_indices)), max_total)
        lo, hi = (
            max(0, min_total - len(required_indices)),
            max(0, max_total - len(required_indices)),
        )
        extra = random.randint(lo, hi) if hi >= lo else 0
        chosen = list(required_indices) + (random.sample(pool, extra) if extra > 0 else [])
        if use_constraints_helper:
            chosen = apply_multiple_constraints(
                chosen,
                option_count,
                min_required,
                max_allowed,
                required_indices,
                blocked_indices,
                pool,
            )
        return await _finalize(chosen)

    sanitized = [_sanitize_prob(p) for p in selection_probs[:option_count]]
    sanitized.extend([0.0] * max(0, option_count - len(sanitized)))
    strict_ratio = is_strict_ratio_question(ctx, current)
    if not strict_ratio:
        sanitized = [min(100.0, p) for p in apply_persona_boost(option_texts, sanitized)]
    for idx in (*blocked_indices, *required_indices):
        sanitized[idx] = 0.0

    positive = [i for i, p in enumerate(sanitized) if p > 0]
    if strict_ratio:
        req_sel = normalize_fn(required_indices, option_count)[:max_allowed]
        max_total = min(max_allowed, len(req_sel) + len(positive))
        min_total = min(max(min_required, len(req_sel)), max_total)
        target = max(
            min_total,
            min(
                max_total,
                len(req_sel) + stochastic_round(sum(sanitized[i] for i in positive) / 100.0),
            ),
        )
        sampled = weighted_sample_without_replacement(
            positive, [sanitized[i] for i in positive], max(0, target - len(req_sel))
        )
        return await _finalize(req_sel + sampled)

    if not positive and not required_indices:
        return None
    mask: list[int] = []
    if positive:
        for _ in range(32):
            mask = [1 if random.random() < (p / 100.0) else 0 for p in sanitized]
            if any(mask):
                break
        if not any(mask):
            mask = [0] * option_count
            mask[random.choice(positive)] = 1
    selected = [i for i, flag in enumerate(mask) if flag and sanitized[i] > 0]
    if use_constraints_helper:
        selected = apply_multiple_constraints(
            selected,
            option_count,
            min_required,
            max_allowed,
            required_indices,
            blocked_indices,
            positive,
        )
        return await _finalize(selected or ([random.choice(positive)] if positive else []))
    selected = normalize_fn(required_indices + selected, option_count)
    if len(selected) < min_required:
        selected.extend(
            [i for i in positive if i not in selected and i not in blocked_indices][
                : min_required - len(selected)
            ]
        )
    return await _finalize(selected[:max_allowed])
