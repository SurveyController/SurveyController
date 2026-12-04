from __future__ import annotations

import math
import random
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, cast

from surveycore.core.persona.context import apply_persona_boost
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
from surveycore.providers.answering import AnswerAction
from surveycore.providers.answering.option_fill import default_missing_option_fill
from surveycore.providers.answering.selection import (
    apply_multiple_constraints,
    coerce_positive_int,
    normalize_selected_indices,
    ordered_selected_indices,
)
from surveycore.providers.contracts import SurveyQuestionMeta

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
    if selected_text and fill_value:
        return f"{selected_text} / {fill_value}"
    return fill_value or selected_text


async def build_single_like_action(
    driver: Any,
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    is_dropdown: bool,
    option_texts: list[str],
    option_count: int,
    forced_index: int | None = None,
    question_id: str = "",
    psycho_plan: Any | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
    weighted_index_fn: Callable[[list[float]], int] = weighted_index,
    tendency_index_fn: Callable[..., int] = get_tendency_index,
    resolve_fill_fn: Callable[..., Awaitable[str | None]] = resolve_option_fill_text_from_config,
) -> AnswerAction:
    config = ctx.config
    current = int(question.num or 0)
    dimension = config.question_dimension_map.get(current)
    has_reliability_dimension = isinstance(dimension, str) and bool(str(dimension).strip())
    strict_ratio = False

    if forced_index is None:
        cache = getattr(config, "_normalized_single_prob_cache", None)
        if cache is None:
            cache = {}
            setattr(config, "_normalized_single_prob_cache", cache)
        prob_list = config.droplist_prob if is_dropdown else config.single_prob
        raw_prob = prob_list[config_index] if config_index < len(prob_list) else -1
        cache_key = (is_dropdown, config_index, option_count, id(raw_prob))
        cached_probs = cache.get(cache_key)
        if cached_probs is None:
            normalized = normalize_droplist_probs(raw_prob, option_count)
            is_uniform = len(normalized) <= 1 or min(normalized) == max(normalized)
            cached_probs = (tuple(normalized), is_uniform)
            cache[cache_key] = cached_probs
        base_probs_tuple, is_uniform_reference = cached_probs
        probabilities = list(base_probs_tuple)
        strict_ratio = is_strict_ratio_question(ctx, current)
        if not strict_ratio:
            probabilities = apply_persona_boost(option_texts, probabilities)
            is_uniform_reference = False
        if not is_dropdown and not has_reliability_dimension:
            probabilities = apply_single_like_consistency(probabilities, current)
            is_uniform_reference = False
        if strict_ratio or has_reliability_dimension:
            strict_reference = base_probs_tuple if is_uniform_reference else list(probabilities)
            probabilities = resolve_distribution_probabilities(
                probabilities,
                option_count,
                ctx,
                current,
                psycho_plan=psycho_plan,
            )
            if (not is_dropdown or strict_ratio) and not is_uniform_reference:
                probabilities = enforce_reference_rank_order(probabilities, strict_reference)
        selected_index = (
            tendency_index_fn(
                option_count,
                probabilities,
                dimension=dimension,
                psycho_plan=psycho_plan,
                question_index=current,
            )
            if has_reliability_dimension
            else weighted_index_fn(probabilities)
        )
    else:
        selected_index = forced_index

    selected_text = option_texts[selected_index] if selected_index < len(option_texts) else ""
    fill_table = (
        config.droplist_option_fill_texts if is_dropdown else config.single_option_fill_texts
    )
    fill_entries = fill_table[config_index] if config_index < len(fill_table) else None
    if fill_entries is None and resolve_fill_fn is resolve_option_fill_text_from_config:
        fill_value: str | None = None
    else:
        fill_value = await resolve_fill_fn(
            fill_entries,
            selected_index,
            driver=driver,
            question_title=str(question.title or ""),
            question_number=current,
            option_text=selected_text,
            ctx=ctx,
            thread_name=thread_name,
            allow_ai_placeholder=allow_ai_placeholder,
            ai_placeholder_text=build_pending_ai_option_fill_answer(current, selected_index),
        )
    if question.fillable_options:
        fill_value = default_missing_option_fill(question, selected_index, fill_value)
    kwargs: dict[str, Any] = {
        "question_num": current,
        "kind": "select" if is_dropdown else "choice",
        "selected_indices": (selected_index,),
        "option_fill_texts": ((selected_index, fill_value),) if fill_value else (),
        "selected_texts": (_format_selected_text(selected_text, fill_value),),
        "record_type": "dropdown" if is_dropdown else "single",
        "pending_distribution_choices": (
            ((selected_index, option_count, None),)
            if forced_index is None and (strict_ratio or has_reliability_dimension)
            else ()
        ),
    }
    if not is_dropdown:
        kwargs["input_type"] = "radio"
    if question_id:
        kwargs["question_id"] = question_id
    return AnswerAction(**kwargs)


async def build_text_action(
    question: SurveyQuestionMeta,
    config_index: int,
    ctx: ExecutionState,
    *,
    provider_label: str,
    question_id: str = "",
    preset_values: list[Any] | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
    ai_generate_fn: Callable[..., Awaitable[Any]] = agenerate_ai_answer,
) -> AnswerAction:
    config = ctx.config
    current = int(question.num or 0)
    blank_count = max(1, int(getattr(question, "text_inputs", 1) or 1))
    text_values: list[Any]

    if preset_values is not None:
        text_values = list(preset_values)
    else:
        ai_enabled = (
            bool(config.text_ai_flags[config_index])
            if config_index < len(config.text_ai_flags)
            else False
        )
        if ai_enabled:
            cached_answers = ctx.get_ai_prefill_answer(thread_name, current)
            if cached_answers:
                text_values = [
                    str(item or "").strip() or DEFAULT_FILL_TEXT for item in cached_answers
                ]
            elif allow_ai_placeholder:
                text_values = [
                    build_pending_ai_text_answer(current, blank_index)
                    for blank_index in range(blank_count)
                ]
            else:
                question_type = "multi_fill_blank" if blank_count > 1 else "fill_blank"
                try:
                    generated = await ai_generate_fn(
                        str(question.title or ""),
                        question_type=question_type,
                        blank_count=blank_count,
                        description=str(question.description or ""),
                        question_number=current,
                        ctx=ctx,
                    )
                except AIRuntimeError as exc:
                    raise AIRuntimeError(
                        f"{provider_label}第{current}题 AI 生成失败：{exc}"
                    ) from exc
                text_values = (
                    [str(item or "").strip() or DEFAULT_FILL_TEXT for item in list(generated or [])]
                    if isinstance(generated, list)
                    else [str(generated or "").strip() or DEFAULT_FILL_TEXT]
                )
        else:
            text_entry_types = list(getattr(config, "text_entry_types", []) or [])
            multi_text_blank_modes = list(getattr(config, "multi_text_blank_modes", []) or [])
            multi_text_blank_ranges = list(getattr(config, "multi_text_blank_int_ranges", []) or [])
            text_values = resolve_text_values_from_config(
                config.texts[config_index]
                if config_index < len(config.texts)
                else [DEFAULT_FILL_TEXT],
                config.texts_prob[config_index] if config_index < len(config.texts_prob) else [1.0],
                blank_count=blank_count,
                entry_type=str(
                    text_entry_types[config_index]
                    if config_index < len(text_entry_types)
                    else "text"
                ),
                blank_modes=(
                    multi_text_blank_modes[config_index]
                    if config_index < len(multi_text_blank_modes)
                    else []
                ),
                blank_int_ranges=(
                    multi_text_blank_ranges[config_index]
                    if config_index < len(multi_text_blank_ranges)
                    else []
                ),
            )

    if not text_values:
        text_values = [DEFAULT_FILL_TEXT]
    if len(text_values) < blank_count:
        text_values.extend([text_values[-1]] * (blank_count - len(text_values)))

    kwargs: dict[str, Any] = {
        "question_num": current,
        "kind": "text",
        "text_values": cast(
            Any,
            tuple(
                item if not isinstance(item, str) else str(item or "").strip() or DEFAULT_FILL_TEXT
                for item in text_values[:blank_count]
            ),
        ),
        "record_type": "text",
    }
    if question_id:
        kwargs["question_id"] = question_id
    return AnswerAction(**kwargs)


async def build_multiple_action(
    driver: Any,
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
    min_required = max(1, min(coerce_positive_int(question.multi_min_limit, 1), option_count))
    max_allowed = max(
        1,
        min(
            coerce_positive_int(question.multi_max_limit, option_count) or option_count,
            option_count,
        ),
    )
    if min_required > max_allowed:
        min_required = max_allowed

    must_select_indices, must_not_select_indices, _ = get_multiple_rule_constraint(
        current, option_count
    )
    required_indices = normalize_fn(sorted(must_select_indices or []), option_count)
    blocked_indices = normalize_fn(sorted(must_not_select_indices or []), option_count)

    async def _finalize(selected_indices: Sequence[int]) -> AnswerAction | None:
        selected = normalize_fn(list(selected_indices), option_count)
        if not selected:
            return None
        fill_entries = (
            config.multiple_option_fill_texts[config_index]
            if config_index < len(config.multiple_option_fill_texts)
            else None
        )
        fill_texts: list[tuple[int, str]] = []
        selected_texts: list[str] = []
        for option_idx in selected:
            selected_text = option_texts[option_idx] if option_idx < len(option_texts) else ""
            fill_value = await resolve_fill_fn(
                fill_entries,
                option_idx,
                driver=driver,
                question_title=str(question.title or ""),
                question_number=current,
                option_text=selected_text,
                ctx=ctx,
                thread_name=thread_name,
                allow_ai_placeholder=allow_ai_placeholder,
                ai_placeholder_text=build_pending_ai_option_fill_answer(current, option_idx),
            )
            fill_value = default_missing_option_fill(question, option_idx, fill_value)
            if fill_value:
                fill_texts.append((option_idx, fill_value))
                selected_text = _format_selected_text(selected_text, fill_value)
            selected_texts.append(selected_text)
        kwargs: dict[str, Any] = {
            "question_num": current,
            "kind": "choice",
            "input_type": "checkbox",
            "selected_indices": tuple(selected),
            "option_fill_texts": tuple(fill_texts),
            "selected_texts": tuple(selected_texts),
            "record_type": "multiple",
        }
        if question_id:
            kwargs["question_id"] = question_id
        return AnswerAction(**kwargs)

    if forced_indices is not None:
        return await _finalize(forced_indices)

    selection_probabilities = (
        config.multiple_prob[config_index]
        if config_index < len(config.multiple_prob)
        else [50.0] * option_count
    )
    if selection_probabilities == -1 or (
        isinstance(selection_probabilities, list)
        and len(selection_probabilities) == 1
        and selection_probabilities[0] == -1
    ):
        available_pool = [
            idx
            for idx in range(option_count)
            if idx not in blocked_indices and idx not in required_indices
        ]
        min_total = max(min_required, len(required_indices))
        max_total = min(max_allowed, len(required_indices) + len(available_pool))
        if min_total > max_total:
            min_total = max_total
        extra_min = max(0, min_total - len(required_indices))
        extra_max = max(0, max_total - len(required_indices))
        extra_count = random.randint(extra_min, extra_max) if extra_max >= extra_min else 0
        sampled = random.sample(available_pool, extra_count) if extra_count > 0 else []
        chosen = list(required_indices) + sampled
        if use_constraints_helper:
            chosen = apply_multiple_constraints(
                chosen,
                option_count,
                min_required,
                max_allowed,
                required_indices,
                blocked_indices,
                available_pool,
            )
        return await _finalize(chosen)

    sanitized_probabilities: list[float] = []
    for raw_prob in selection_probabilities:
        try:
            prob_value = float(raw_prob)
        except Exception:
            prob_value = 0.0
        if math.isnan(prob_value) or math.isinf(prob_value):
            prob_value = 0.0
        sanitized_probabilities.append(max(0.0, min(100.0, prob_value)))
    if len(sanitized_probabilities) < option_count:
        sanitized_probabilities.extend([0.0] * (option_count - len(sanitized_probabilities)))
    elif len(sanitized_probabilities) > option_count:
        sanitized_probabilities = sanitized_probabilities[:option_count]

    strict_ratio = is_strict_ratio_question(ctx, current)
    if not strict_ratio:
        boosted = apply_persona_boost(option_texts, sanitized_probabilities)
        sanitized_probabilities = [min(100.0, prob) for prob in boosted]
    for idx in blocked_indices:
        sanitized_probabilities[idx] = 0.0
    for idx in required_indices:
        sanitized_probabilities[idx] = 0.0

    if strict_ratio:
        positive_optional = [
            idx
            for idx, prob in enumerate(sanitized_probabilities)
            if prob > 0 and idx not in blocked_indices and idx not in required_indices
        ]
        required_selected = normalize_fn(required_indices, option_count)[:max_allowed]
        min_total = max(min_required, len(required_selected))
        max_total = min(max_allowed, len(required_selected) + len(positive_optional))
        if min_total > max_total:
            min_total = max_total
        expected_optional = sum(sanitized_probabilities[idx] for idx in positive_optional) / 100.0
        total_target = max(
            min_total, min(max_total, len(required_selected) + stochastic_round(expected_optional))
        )
        sampled_optional = weighted_sample_without_replacement(
            positive_optional,
            [sanitized_probabilities[idx] for idx in positive_optional],
            max(0, total_target - len(required_selected)),
        )
        return await _finalize(required_selected + sampled_optional)

    positive_indices = [idx for idx, prob in enumerate(sanitized_probabilities) if prob > 0]
    if not positive_indices and not required_indices:
        return None
    selection_mask: list[int] = []
    attempts = 0
    if positive_indices:
        while sum(selection_mask) == 0 and attempts < 32:
            selection_mask = [
                1 if random.random() < (prob / 100.0) else 0 for prob in sanitized_probabilities
            ]
            attempts += 1
        if sum(selection_mask) == 0:
            selection_mask = [0] * option_count
            selection_mask[random.choice(positive_indices)] = 1
    selected = [
        idx
        for idx, selected_flag in enumerate(selection_mask)
        if selected_flag == 1 and sanitized_probabilities[idx] > 0
    ]
    if use_constraints_helper:
        selected = apply_multiple_constraints(
            selected,
            option_count,
            min_required,
            max_allowed,
            required_indices,
            blocked_indices,
            positive_indices,
        )
        if not selected and positive_indices:
            selected = [random.choice(positive_indices)]
        return await _finalize(selected)

    selected = normalize_fn(required_indices + selected, option_count)
    if len(selected) < min_required:
        missing = [
            idx for idx in positive_indices if idx not in selected and idx not in blocked_indices
        ]
        while len(selected) < min_required and missing:
            selected.append(missing.pop(0))
    return await _finalize(selected[:max_allowed])
