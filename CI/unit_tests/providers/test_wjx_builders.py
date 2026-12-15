from __future__ import annotations

import pytest
from surveycore.core.persona.context import get_answered, reset_context
from surveycore.core.questions import consistency
from surveycore.providers.answering import builders as core_builders
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.providers.http_runtime_fakes import _async_result
from software.core.ai import runtime as ai_runtime
from software.core.task import ExecutionConfig, ExecutionState
from wjx.provider import answering_builders as wjx_builders
from wjx.provider import http_runtime as wjx_http


def _make_state(**attrs) -> tuple[ExecutionConfig, ExecutionState]:
    config = ExecutionConfig(survey_provider="wjx")
    for k, v in attrs.items():
        setattr(config, k, v)
    return config, ExecutionState(config=config)


@pytest.mark.asyncio
async def test_wjx_builder_allows_logic_question_for_http(monkeypatch) -> None:
    _, state = _make_state(
        question_config_index_map={1: ("single", 0)},
        single_prob=[[0.0, 1.0]],
        single_option_fill_texts=[None],
    )
    q = SurveyQuestionMeta(
        num=1,
        title="Q1",
        type_code="3",
        has_jump=True,
        logic_parse_status="complete",
        jump_rules=[{"option_index": 1, "jumpto": 2}],
        option_texts=["A", "B"],
        options=2,
    )
    monkeypatch.setattr(core_builders, "weighted_index", lambda _p: 1)
    monkeypatch.setattr(core_builders, "resolve_option_fill_text_from_config", _async_result(None))
    action = await wjx_builders.build_answer_action(None, q, state, psycho_plan=None)
    assert action is not None and action.selected_indices == (1,)


@pytest.mark.asyncio
async def test_wjx_action_plan_records_previous_choice_before_consistency_rule(monkeypatch) -> None:
    reset_context()
    consistency.reset_consistency_context(
        [
            {
                "id": "q1-to-q2",
                "condition_question_num": 1,
                "condition_mode": "selected",
                "condition_option_indices": [0],
                "target_question_num": 2,
                "action_mode": "must_select",
                "target_option_indices": [1],
            }
        ]
    )
    config, state = _make_state(
        question_config_index_map={1: ("single", 0), 2: ("single", 1)},
        single_prob=[[1.0, 0.0], [1.0, 1.0]],
        questions_metadata={
            1: SurveyQuestionMeta(
                num=1, title="Q1", type_code="3", options=2, option_texts=["A", "B"]
            ),
            2: SurveyQuestionMeta(
                num=2, title="Q2", type_code="3", options=2, option_texts=["A", "B"]
            ),
        },
    )
    monkeypatch.setattr(core_builders, "weighted_index", lambda probs: probs.index(max(probs)))
    plan = await wjx_http._build_action_plan(
        config, state, psycho_plan=None, stop_signal=None, thread_name="worker-1"
    )
    assert [a.selected_indices for a in plan.actions] == [(0,), (1,)]
    assert get_answered()[1].selected_indices == [0]


@pytest.mark.asyncio
async def test_wjx_action_plan_records_prefilled_ai_text_and_pending_once(monkeypatch) -> None:
    reset_context()
    config, state = _make_state(
        question_config_index_map={1: ("single", 0), 2: ("text", 0)},
        single_prob=[[1.0, 0.0]],
        single_option_fill_texts=[["__AI_FILL__", None]],
        text_ai_flags=[True],
        question_dimension_map={1: "dimension"},
        questions_metadata={
            1: SurveyQuestionMeta(
                num=1, title="Q1", type_code="3", options=2, option_texts=["A", "B"]
            ),
            2: SurveyQuestionMeta(num=2, title="职业", type_code="1", text_inputs=1),
        },
    )
    monkeypatch.setattr(core_builders, "weighted_index", lambda _p: 0)
    monkeypatch.setattr(ai_runtime, "agenerate_answer", _async_result("真实职业"))
    plan = await wjx_http._build_action_plan(
        config, state, psycho_plan=None, stop_signal=None, thread_name="worker-ai"
    )
    assert get_answered()[2].text_answer == "真实职业"
    assert "__AI_" not in get_answered()[2].text_answer
    assert plan.actions[1].text_values == ("真实职业",)
    assert state.distribution_pending_by_thread["worker-ai"] == [("q:1", 0, 2)]


@pytest.mark.asyncio
async def test_wjx_builder_defaults_selected_fillable_option_text() -> None:
    _, state = _make_state(
        question_config_index_map={9: ("single", 0)},
        single_prob=[[0.0, 1.0, 0.0]],
        single_option_fill_texts=[None],
    )
    q = SurveyQuestionMeta(
        num=9,
        title="您对乌江寨整体的满意度如何？",
        type_code="3",
        option_texts=["非常满意", "一般（需要我们改进的地方）", "不满意（需要我们改进的地方）"],
        options=3,
        fillable_options=[1, 2],
    )
    action = await wjx_builders.build_answer_action(None, q, state, psycho_plan=None)
    assert (
        action is not None
        and action.selected_indices == (1,)
        and action.option_fill_texts == ((1, "无"),)
    )
    assert wjx_http._submitdata_from_actions([action], questions=[q]) == "9$2^无"


@pytest.mark.asyncio
async def test_wjx_builder_uses_prefilled_ai_text_and_option_fill(monkeypatch) -> None:
    async def fail_ai(*_a, **_kw):
        raise AssertionError("命中预取答案后不该再调用单题 AI")

    monkeypatch.setattr(core_builders, "agenerate_ai_answer", fail_ai)
    monkeypatch.setattr(core_builders, "weighted_index", lambda _p: 0)

    _, state_text = _make_state(question_config_index_map={1: ("text", 0)}, text_ai_flags=[True])
    state_text.set_ai_prefill_answers("slot-1", {1: ("预填答案",)})
    q_text = SurveyQuestionMeta(num=1, title="请填写职业", type_code="1", text_inputs=1)
    act_text = await wjx_builders.build_answer_action(
        None, q_text, state_text, psycho_plan=None, thread_name="slot-1"
    )
    assert (
        act_text is not None and act_text.kind == "text" and act_text.text_values == ("预填答案",)
    )

    _, state_opt = _make_state(
        question_config_index_map={1: ("single", 0)},
        single_prob=[[1.0, 0.0]],
        single_option_fill_texts=[["__AI_FILL__", None]],
    )
    state_opt.set_ai_option_fill_prefill_answers("slot-opt-1", {(1, 0): "补充说明"})
    q_opt = SurveyQuestionMeta(
        num=1, title="请选择水果", type_code="3", option_texts=["苹果", "香蕉"], options=2
    )
    act_opt = await wjx_builders.build_answer_action(
        None, q_opt, state_opt, psycho_plan=None, thread_name="slot-opt-1"
    )
    assert act_opt is not None and act_opt.option_fill_texts == ((0, "补充说明"),)


async def test_wjx_action_plan_uses_locked_psychometric_sample() -> None:
    from surveycore.core.psychometrics.joint_optimizer import (
        CombinedPsychometricPlan,
        JointPsychometricSamplePlan,
    )

    config, state = _make_state(
        question_config_index_map={1: ("single", 0), 2: ("matrix", 0)},
        single_prob=[[1.0, 1.0]],
        matrix_prob=[[1.0, 1.0], [1.0, 1.0]],
        question_dimension_map={1: "体验", 2: "体验"},
        questions_metadata={
            1: SurveyQuestionMeta(
                num=1, title="选择", type_code="3", options=2, option_texts=["差", "好"]
            ),
            2: SurveyQuestionMeta(num=2, title="矩阵", type_code="6", options=2, rows=2),
        },
    )
    sample = JointPsychometricSamplePlan(0, {"q:1": 1, "q:2:row:0": 0, "q:2:row:1": 1}, {})
    plan = await wjx_http._build_action_plan(
        config,
        state,
        psycho_plan=CombinedPsychometricPlan(primary=sample),
        stop_signal=None,
        thread_name="locked",
    )
    assert plan.actions[0].selected_indices == (1,)
    assert plan.actions[1].matrix_indices == (0, 1)
    assert len(state.distribution_pending_by_thread["locked"]) == 3
