from __future__ import annotations

import threading

from surveycore.providers.errors import SubmissionVerificationRequiredError

from software.core.ai.runtime import AIRuntimeError
from software.core.engine import runtime_error_handlers
from software.core.engine.failure_reason import FailureReason
from software.core.engine.run_stop_policy import RunStopPolicy
from software.core.task import ExecutionConfig, ExecutionState


def test_ai_runtime_error_stops_on_fifth_failure() -> None:
    config = ExecutionConfig(fail_threshold=5, stop_on_fail_enabled=True)
    state, stop = ExecutionState(config=config), threading.Event()
    policy = RunStopPolicy(config, state)
    limit = runtime_error_handlers.AI_FILL_FAIL_THRESHOLD
    for _ in range(limit - 1):
        stopped = runtime_error_handlers.handle_ai_runtime_error(
            AIRuntimeError("AI 调用失败：临时故障"),
            stop,
            thread_name="Worker-1",
            stop_policy=policy,
            state=state,
        )
    assert not stopped and not stop.is_set() and state.cur_fail == limit - 1
    assert state.get_terminal_stop_snapshot()[0] == ""

    stopped = runtime_error_handlers.handle_ai_runtime_error(
        AIRuntimeError("AI 调用失败：临时故障"),
        stop,
        thread_name="Worker-1",
        stop_policy=policy,
        state=state,
    )
    assert stopped and stop.is_set()
    assert state.get_terminal_stop_snapshot()[:2] == (
        "ai_unstable",
        FailureReason.FILL_FAILED.value,
    )


def test_submission_verification_error_stops_immediately() -> None:
    state, stop = (
        ExecutionState(config=ExecutionConfig(fail_threshold=5, stop_on_fail_enabled=True)),
        threading.Event(),
    )
    stopped = runtime_error_handlers.handle_submission_verification_error(
        SubmissionVerificationRequiredError(
            "问卷星触发智能验证，当前链路已停止。请启用随机 IP 后再提交。"
        ),
        stop,
        thread_name="Worker-1",
        state=state,
    )
    snap = state.get_terminal_stop_snapshot()
    assert stopped and stop.is_set()
    assert snap[:2] == (
        "submission_verification",
        FailureReason.SUBMISSION_VERIFICATION_REQUIRED.value,
    )
    assert "启用随机 IP" in snap[2]
