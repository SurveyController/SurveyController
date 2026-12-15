from __future__ import annotations

from collections.abc import Iterable, Sequence

from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.text_values import (
    resolve_option_fill_text_from_config,
    resolve_text_values_from_config,
)
from surveycore.core.questions.utils import (
    OPTION_FILL_AI_TOKEN,
)
from surveycore.models import OptionFillText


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


__all__ = [
    "has_ai_fill_entries",
    "has_ai_option_fill_text",
    "resolve_option_fill_text_from_config",
    "resolve_text_values_from_config",
]
