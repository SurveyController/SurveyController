from __future__ import annotations

import pytest
from surveycore.providers.answering import builders as core_builders
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.task import ExecutionConfig, ExecutionState
from tencent.provider import answering_builders as qq_builders


def _make_state(**attrs) -> ExecutionState:
    config = ExecutionConfig(survey_provider="qq")
    for k, v in attrs.items():
        setattr(config, k, v)
    return ExecutionState(config=config)


@pytest.mark.asyncio
async def test_qq_builder_uses_prefilled_ai_text_and_option_fill(monkeypatch) -> None:
    async def fail_ai(*_a, **_kw):
        raise AssertionError("命中预取答案后不该再调用单题 AI")

    monkeypatch.setattr(core_builders, "agenerate_ai_answer", fail_ai)
    monkeypatch.setattr(core_builders, "weighted_index", lambda _p: 0)

    state_text = _make_state(question_config_index_map={1: ("text", 0)}, text_ai_flags=[True])
    state_text.set_ai_prefill_answers("slot-2", {1: ("上海", "羽毛球")})
    q_text = SurveyQuestionMeta(
        num=1,
        title="请依次填写城市和爱好",
        provider="qq",
        provider_question_id="q1",
        provider_type="text",
        text_inputs=2,
    )
    a_text = await qq_builders.build_answer_action(
        None, q_text, state_text, psycho_plan=None, thread_name="slot-2"
    )
    assert a_text is not None and a_text.kind == "text" and a_text.text_values == ("上海", "羽毛球")

    state_opt = _make_state(
        question_config_index_map={1: ("single", 0)},
        single_prob=[[1.0, 0.0]],
        single_option_fill_texts=[["__AI_FILL__", None]],
    )
    state_opt.set_ai_option_fill_prefill_answers("slot-opt-2", {(1, 0): "补充信息"})
    q_opt = SurveyQuestionMeta(
        num=1,
        title="请选择职业方向",
        provider="qq",
        provider_question_id="q1",
        provider_type="radio",
        option_texts=["技术", "产品"],
        options=2,
    )
    a_opt = await qq_builders.build_answer_action(
        None, q_opt, state_opt, psycho_plan=None, thread_name="slot-opt-2"
    )
    assert a_opt is not None and a_opt.option_fill_texts == ((0, "补充信息"),)
