from __future__ import annotations

from collections.abc import Iterable, Sequence

from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.text_values import resolve_text_values_from_config
from surveycore.core.questions.utils import (
    OPTION_FILL_AI_TOKEN,
    get_fill_text_from_config,
    resolve_dynamic_text_token,
)
from surveycore.models import OptionFillText

from software.core.ai.runtime import (
    AIRuntimeError,
    agenerate_ai_answer,
    build_ai_option_fill_prompt,
)
from software.core.task import ExecutionState
from software.core.text_constants import DEFAULT_FILL_TEXT


def has_ai_option_fill_text(fill_entries: Sequence[OptionFillText] | None) -> bool:
    return any(
        candidate.strip() == OPTION_FILL_AI_TOKEN
        for value in fill_entries or ()
        if value is not None
        for candidate in (value if isinstance(value, list) else (value,))
    )


def has_ai_fill_entries(entries: Iterable[QuestionEntry]) -> bool:
    return any(
        entry.ai_enabled
        or any(entry.multi_text_blank_ai_flags or ())
        or has_ai_option_fill_text(entry.option_fill_texts)
        for entry in entries
    )


async def resolve_option_fill_text_from_config(
    fill_entries: Sequence[OptionFillText] | None,
    option_index: int,
    *,
    question_title: str = "",
    question_number: int = 0,
    option_text: str | None = None,
    driver: object | None = None,
    ctx: ExecutionState | None = None,
    thread_name: str = "",
    allow_ai_placeholder: bool = False,
    ai_placeholder_text: str = DEFAULT_FILL_TEXT,
) -> str | None:
    del driver
    text = get_fill_text_from_config(fill_entries, option_index)
    if text is None:
        return None
    if text != OPTION_FILL_AI_TOKEN:
        return resolve_dynamic_text_token(text)
    if ctx is not None:
        cached = ctx.get_ai_option_fill_prefill_answer(thread_name, question_number, option_index)
        if cached:
            return cached
    if allow_ai_placeholder:
        return ai_placeholder_text or DEFAULT_FILL_TEXT

    ai_prompt = build_ai_option_fill_prompt(
        question_title=question_title,
        question_number=question_number,
        option_text=str(option_text or ""),
    )

    try:
        answer = await agenerate_ai_answer(ai_prompt, question_type="fill_blank", ctx=ctx)
    except AIRuntimeError as exc:
        raise AIRuntimeError(f"第{question_number}题附加填空 AI 生成失败：{exc}") from exc
    return str(answer).strip() or DEFAULT_FILL_TEXT


__all__ = [
    "OPTION_FILL_AI_TOKEN",
    "resolve_option_fill_text_from_config",
    "resolve_text_values_from_config",
]
