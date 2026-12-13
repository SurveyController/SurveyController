from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from surveycore.providers.contracts import SurveyQuestionMeta

import software.core.engine.async_round_resources as round_resources
from CI.unit_tests.engine.async_runtime_loop_fakes import _build_runner
from software.core.task import ExecutionConfig, ExecutionState


@pytest.mark.asyncio
async def test_prepare_round_context_marks_terminal_stop_when_reverse_fill_exhausted(
    monkeypatch,
) -> None:
    config = ExecutionConfig(target_num=2, survey_provider="wjx")
    state = ExecutionState(config=config)
    terminal: list[tuple[str, str, str]] = []
    state.reset_pending_distribution = state.release_joint_sample = lambda *_a, **_kw: None
    state.reserve_joint_sample = lambda *_a, **_kw: 0
    state.acquire_reverse_fill_sample = lambda *_a, **_kw: SimpleNamespace(
        status="exhausted", sample=None
    )
    state.mark_terminal_stop = lambda cat, *, failure_reason, message: terminal.append(
        (cat, failure_reason, message)
    )
    monkeypatch.setattr(
        round_resources,
        "ensure_joint_psychometric_answer_plan",
        lambda _c: SimpleNamespace(sample_count=2),
    )
    runner, _, ctx, _ = _build_runner(config=config, state=state)
    assert await runner._prepare_round_context() is False
    assert terminal[0][0] == "reverse_fill_exhausted" and ctx.stop_event.is_set()


@pytest.mark.asyncio
async def test_http_runtime_block_reason_and_run_stop_without_fallback() -> None:
    config = ExecutionConfig(url="https://www.wjx.cn/vm/demo.aspx", survey_provider="wjx")
    config.questions_metadata = {
        1: SurveyQuestionMeta(
            num=1,
            title="Q1",
            has_jump=True,
            logic_parse_status="complete",
            jump_rules=[{"option_index": 0, "jumpto": 2}],
        ),
        2: SurveyQuestionMeta(num=2, title="Q2"),
    }
    runner, state, ctx, scheduler = _build_runner(config=config)
    assert runner.http_submitter.resolve_block_reason() == ""

    config.questions_metadata = {
        1: SurveyQuestionMeta(
            num=1, title="Q1", has_jump=True, jump_rules=[{"option_index": 0, "jumpto": 1}]
        ),
    }
    assert "第1题" in runner.http_submitter.resolve_block_reason()

    await runner.run()
    await asyncio.sleep(0)
    assert ctx.stop_event.is_set() and scheduler.release_calls == []
    assert runner.stop_policy.failure_calls[0]["status_text"] == "纯 HTTP 不支持"
    assert "第1题" in str(runner.stop_policy.failure_calls[0]["log_message"])
    assert state.get_terminal_stop_snapshot()[0] == "http_runtime_only"
