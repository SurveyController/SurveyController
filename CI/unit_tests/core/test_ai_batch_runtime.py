from __future__ import annotations

import pytest
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.ai import batch_runtime
from software.core.ai.runtime import (
    AIErrorKind,
    AIRuntimeError,
    build_pending_ai_option_fill_answer,
    build_pending_ai_text_answer,
)
from software.core.task import ExecutionConfig, ExecutionState
from software.integrations.ai.errors import AIConfigurationError


@pytest.mark.asyncio
async def test_batch_ai_configuration_error_is_not_retried(monkeypatch) -> None:
    calls: list[int] = []

    async def fail_cfg(*_a, **_kw):
        calls.append(1)
        raise AIConfigurationError("missing API key")

    monkeypatch.setattr(batch_runtime, "agenerate_answer", fail_cfg)
    with pytest.raises(AIRuntimeError) as error:
        await batch_runtime._generate_batch_answer(
            batch_runtime.AIBatchItem(
                item_id="q1", question_type="fill_blank", question_content="职业"
            ),
            ExecutionState(config=ExecutionConfig()),
        )
    assert (
        error.value.kind is AIErrorKind.CONFIGURATION and not error.value.retryable and calls == [1]
    )


def test_build_ai_batch_items_and_placeholder_guard() -> None:
    questions = [
        SurveyQuestionMeta(num=1, title="你喜欢的水果", option_texts=["苹果", "香蕉"], options=2),
        SurveyQuestionMeta(num=2, title="请填写职业", text_inputs=1),
    ]
    actions = [
        AnswerAction(
            question_num=1,
            kind="choice",
            selected_indices=(0,),
            option_fill_texts=((0, build_pending_ai_option_fill_answer(1, 0)),),
        ),
        AnswerAction(
            question_num=2, kind="text", text_values=(build_pending_ai_text_answer(2, 0),)
        ),
    ]
    items, q_map, opt_map = batch_runtime._build_ai_batch_items_for_actions(questions, actions)
    assert [item.item_id for item in items] == ["q1_opt0", "q2"]
    assert q_map == {"q2": 2} and opt_map == {"q1_opt0": (1, 0)}
    with pytest.raises(RuntimeError, match="第42题"):
        batch_runtime.assert_no_ai_placeholders_in_actions(
            [
                AnswerAction(
                    question_num=42, kind="text", text_values=(build_pending_ai_text_answer(42, 0),)
                )
            ],
            provider_label="问卷星",
        )


@pytest.mark.asyncio
async def test_prefill_provider_ai_answers_replaces_placeholders_and_raises_when_incomplete(
    monkeypatch,
) -> None:
    config = ExecutionConfig(survey_provider="wjx", ai_mode="provider")
    state = ExecutionState(config=config)
    questions = [
        SurveyQuestionMeta(num=1, title="请填写职业", text_inputs=2),
        SurveyQuestionMeta(num=2, title="请选择水果", option_texts=["苹果"], options=1),
    ]
    actions = [
        AnswerAction(
            question_num=1,
            kind="text",
            text_values=(build_pending_ai_text_answer(1, 0), build_pending_ai_text_answer(1, 1)),
        ),
        AnswerAction(
            question_num=2,
            kind="choice",
            selected_indices=(0,),
            selected_texts=("苹果",),
            option_fill_texts=((0, build_pending_ai_option_fill_answer(2, 0)),),
        ),
    ]
    calls: list[tuple[str, str, int | None]] = []

    async def fake_generate(question, *, question_type="fill_blank", blank_count=None, ctx=None):
        calls.append((question, question_type, blank_count))
        return '["教师", "三年"]' if question_type == "multi_fill_blank" else "很甜"

    monkeypatch.setattr(batch_runtime, "agenerate_answer", fake_generate)
    summary = await batch_runtime.prefill_ai_answers_for_questions(
        questions, actions, state, thread_name="slot-provider"
    )
    assert (summary.requested, summary.completed) == (2, 2)
    assert actions[0].text_values == ("教师", "三年")
    assert actions[1].option_fill_texts == ((0, "很甜"),) and actions[1].selected_texts == (
        "苹果 / 很甜",
    )
    assert [c[1:] for c in calls] == [("multi_fill_blank", 2), ("fill_blank", None)]

    bad_actions = [
        AnswerAction(
            question_num=1,
            kind="text",
            text_values=(build_pending_ai_text_answer(1, 0), build_pending_ai_text_answer(1, 1)),
        )
    ]
    monkeypatch.setattr(
        batch_runtime, "agenerate_answer", lambda *_a, **_kw: _async_str("只有一个")
    )
    with pytest.raises(RuntimeError, match="AI 批量预取未完成"):
        await batch_runtime.prefill_ai_answers_for_questions(
            questions[:1], bad_actions, state, thread_name="slot-provider"
        )


async def _async_str(val: str) -> str:
    return val
