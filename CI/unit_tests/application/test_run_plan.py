from __future__ import annotations

import pytest
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.application.run_plan import prepare_run_config, question_id
from software.core.config.codec import set_question_id
from software.core.config.schema import RuntimeConfig


def test_question_id_prefers_provider_identity_and_has_local_identity() -> None:
    provider_question = SurveyQuestionMeta(
        num=3,
        title="联系方式",
        provider="qq",
        provider_question_id="question-3",
        provider_page_id="page-2",
    )
    local_question = SurveyQuestionMeta(num=4, title="满意度", provider="wjx")

    assert question_id(provider_question) == "qq:page-2:question-3"
    assert question_id(local_question) == question_id(
        SurveyQuestionMeta(num=4, title="满意度", provider="wjx")
    )


def test_run_plan_compiles_detached_config_and_question_ids() -> None:
    config = RuntimeConfig(
        question_entries=[QuestionEntry(question_type="single", probabilities=[1], question_num=1)],
        questions_info=[SurveyQuestionMeta(num=1, title="满意度", provider_question_id="q1")],
    )

    prepared = prepare_run_config(config)
    assert vars(prepared.question_entries[0])["question_id"] == "wjx:1:q1"
    probabilities = prepared.question_entries[0].probabilities
    assert isinstance(probabilities, list)
    probabilities.clear()

    assert config.question_entries[0].probabilities == [1]
    assert prepare_run_config(config).question_entries[0].probabilities == [1]


def test_run_plan_keeps_metadata_identity_when_entries_are_a_subset() -> None:
    config = RuntimeConfig(
        question_entries=[QuestionEntry(question_type="single", probabilities=[1], question_num=8)],
        questions_info=[
            SurveyQuestionMeta(num=2, title="前置题"),
            SurveyQuestionMeta(num=8, title="目标题"),
        ],
    )
    assert config.questions_info
    set_question_id(config.questions_info[0], "question-2")
    set_question_id(config.questions_info[1], "question-8")

    prepared = prepare_run_config(config)

    assert vars(prepared.question_entries[0])["question_id"] == "question-8"
    assert prepared.questions_info
    assert [vars(question)["question_id"] for question in prepared.questions_info] == [
        "question-2",
        "question-8",
    ]


def test_run_config_rejects_duplicate_question_ids() -> None:
    entry = QuestionEntry(question_type="single", probabilities=[1], question_num=1)
    config = RuntimeConfig(question_entries=[entry, entry])

    with pytest.raises(ValueError, match="重复的题目 ID"):
        prepare_run_config(config)


def test_run_config_preserves_normalization_and_runtime_credentials() -> None:
    config = RuntimeConfig(proxy_source=" CUSTOM ", ai_api_key="local-test-key")

    prepared = prepare_run_config(config)

    assert prepared.proxy_source == "custom"
    assert prepared.ai_api_key == "local-test-key"
    assert config.proxy_source == " CUSTOM "
