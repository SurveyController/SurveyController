from __future__ import annotations

from collections.abc import Iterable
from hashlib import sha1

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.config.codec import (
    build_runtime_config_snapshot,
    deserialize_runtime_config,
    serialize_runtime_config,
    set_question_id,
)
from software.core.config.schema import RuntimeConfig


def question_id(question: SurveyQuestionMeta | QuestionEntry) -> str:
    stored = str(getattr(question, "question_id", "") or "").strip()
    if stored:
        return stored
    provider = (
        str(
            getattr(question, "provider", None)
            or getattr(question, "survey_provider", None)
            or "wjx"
        )
        .strip()
        .lower()
    )
    provider_id = str(getattr(question, "provider_question_id", "") or "").strip()
    page_id = str(getattr(question, "provider_page_id", "") or "").strip()
    if provider_id:
        return f"{provider}:{page_id}:{provider_id}" if page_id else f"{provider}:{provider_id}"
    raw = "|".join(
        (
            provider,
            page_id,
            str(getattr(question, "num", 0) or getattr(question, "question_num", 0) or 0),
            str(getattr(question, "title", "") or "").strip(),
        )
    )
    digest = sha1(raw.encode("utf-8")).hexdigest()[:12]
    return f"{provider}:local:{digest}"


def prepare_run_config(
    config: RuntimeConfig,
    *,
    question_entries: Iterable[QuestionEntry] | None = None,
    questions_info: Iterable[SurveyQuestionMeta] | None = None,
) -> RuntimeConfig:
    snapshot = build_runtime_config_snapshot(
        config,
        question_entries=list(question_entries) if question_entries is not None else None,
        questions_info=list(questions_info) if questions_info is not None else None,
    )
    info = list(snapshot.questions_info or [])
    entries = list(snapshot.question_entries or [])
    info_by_num = {
        int(getattr(item, "num", 0) or 0): item
        for item in info
        if int(getattr(item, "num", 0) or 0) > 0
    }
    for index, entry in enumerate(entries):
        if not getattr(entry, "question_id", None):
            q_num = int(getattr(entry, "question_num", 0) or 0)
            source = info_by_num.get(q_num)
            if source is None:
                source = info[index] if index < len(info) else entry
            set_question_id(entry, question_id(source))
    if len(entries) != len({question_id(entry) for entry in entries}):
        raise ValueError("运行计划包含重复的题目 ID")
    return deserialize_runtime_config(serialize_runtime_config(snapshot, include_secrets=True))
