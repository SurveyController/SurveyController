from __future__ import annotations

import threading

import pytest
from surveycore.core.reverse_fill.schema import ReverseFillSampleRow, ReverseFillSpec

from software.core.engine.failure_reason import FailureReason
from software.core.engine.run_stop_policy import RunStopPolicy
from software.core.task import ExecutionConfig, ExecutionState


def _build_reverse_fill_state(count: int = 1, *, cur_num: int = 0) -> ExecutionState:
    spec = ReverseFillSpec(
        source_path="demo.xlsx",
        selected_format="wjx_sequence",
        detected_format="wjx_sequence",
        start_row=1,
        total_samples=count,
        available_samples=count,
        target_num=count,
        samples=[
            ReverseFillSampleRow(data_row_number=i, worksheet_row_number=i + 1, answers={})
            for i in range(1, count + 1)
        ],
    )
    state = ExecutionState(
        config=ExecutionConfig(reverse_fill_spec=spec, target_num=count), cur_num=cur_num
    )
    state.initialize_reverse_fill_runtime()
    return state


def test_record_failure_stops_after_reaching_threshold(make_callable_mock) -> None:
    config = ExecutionConfig(fail_threshold=2, stop_on_fail_enabled=True)
    state = ExecutionState(config=config, cur_fail=1)
    state.release_joint_sample = make_callable_mock(return_value=None)
    state.increment_thread_fail = make_callable_mock(side_effect=state.increment_thread_fail)
    stop_signal = threading.Event()
    stopped = RunStopPolicy(config, state).record_failure(
        stop_signal,
        thread_name="Worker-1",
        failure_reason=FailureReason.FILL_FAILED,
        log_message="boom",
    )
    assert stopped and stop_signal.is_set() and state.cur_fail == 2
    assert state.get_terminal_stop_snapshot()[:2] == (
        "fail_threshold",
        FailureReason.FILL_FAILED.value,
    )
    state.release_joint_sample.assert_called_once_with("Worker-1")
    state.increment_thread_fail.assert_called_once()


@pytest.mark.parametrize(
    ("reason", "consume_attempt"),
    [(FailureReason.FILL_FAILED, True), (FailureReason.PROXY_UNAVAILABLE, False)],
)
def test_record_failure_requeues_reverse_fill_row(reason, consume_attempt) -> None:
    state = _build_reverse_fill_state()
    assert isinstance(state.config, ExecutionConfig)
    state.acquire_reverse_fill_sample("Worker-1")
    stop_signal = threading.Event()
    stopped = RunStopPolicy(state.config, state).record_failure(
        stop_signal,
        thread_name="Worker-1",
        failure_reason=reason,
        consume_reverse_fill_attempt=consume_attempt,
    )
    assert not stopped and not stop_signal.is_set()
    assert state.reverse_fill_runtime is not None
    assert list(state.reverse_fill_runtime.queued_row_numbers) == [1]
    if not consume_attempt:
        assert state.reverse_fill_runtime.failure_count_by_row == {}
        assert state.reverse_fill_runtime.discarded_row_numbers == set()


@pytest.mark.parametrize(
    ("num_threads", "initial_fail", "expected_fail"),
    [(32, 15, 16), (10, 4, 5)],
)
def test_failure_threshold_scales_above_ten_threads(
    num_threads, initial_fail, expected_fail
) -> None:
    config = ExecutionConfig(fail_threshold=5, num_threads=num_threads, stop_on_fail_enabled=True)
    state = ExecutionState(config=config, cur_fail=initial_fail)
    stop_signal = threading.Event()
    stopped = RunStopPolicy(config, state).record_failure(
        stop_signal, thread_name="Slot-1", failure_reason=FailureReason.FILL_FAILED
    )
    assert stopped and stop_signal.is_set() and state.cur_fail == expected_fail
    assert state.get_terminal_stop_snapshot()[0] == "fail_threshold"


@pytest.mark.parametrize(
    ("num_threads", "cur_fail", "proxy_fail", "expected_stopped", "expected_cat"),
    [(32, 4, 0, False, ""), (8, 3, 15, True, "proxy_unavailable_threshold")],
)
def test_proxy_unavailable_threshold_and_independent_counter(
    num_threads, cur_fail, proxy_fail, expected_stopped, expected_cat
) -> None:
    config = ExecutionConfig(
        fail_threshold=5, num_threads=num_threads, random_proxy_ip_enabled=True
    )
    state = ExecutionState(
        config=config, cur_fail=cur_fail, proxy_unavailable_fail_count=proxy_fail
    )
    policy = RunStopPolicy(config, state)
    stop_signal = threading.Event()
    stopped = policy.record_failure(
        stop_signal,
        thread_name="Slot-1",
        failure_reason=FailureReason.PROXY_UNAVAILABLE,
        threshold_override=policy.proxy_unavailable_threshold(),
        terminal_stop_category="proxy_unavailable_threshold",
        consume_reverse_fill_attempt=False,
    )
    assert stopped is expected_stopped and stop_signal.is_set() is expected_stopped
    assert state.cur_fail == cur_fail and state.proxy_unavailable_fail_count == proxy_fail + 1
    assert state.get_terminal_stop_snapshot()[0] == expected_cat


def test_record_success_commits_progress_and_triggers_target_stop(make_gui_mock) -> None:
    config = ExecutionConfig(target_num=1, random_proxy_ip_enabled=True)
    state = ExecutionState(config=config, cur_fail=2)
    state.joint_reserved_sample_by_thread["Worker-1"] = 0
    state.distribution_pending_by_thread["Worker-1"] = [("q:1", 1, 3)]
    gui = make_gui_mock("on_random_ip_submission")
    stop_signal = threading.Event()
    assert RunStopPolicy(config, state, gui).record_success(stop_signal, thread_name="Worker-1")
    assert (state.cur_num, state.cur_fail, state.proxy_unavailable_fail_count) == (1, 0, 0)
    assert (
        0 in state.joint_committed_sample_indexes
        and state.distribution_runtime_stats["q:1"]["total"] == 1
    )
    assert stop_signal.is_set() and state.get_terminal_stop_snapshot()[0] == "target_reached"
    gui.on_random_ip_submission.assert_called_once_with(stop_signal)


def test_record_success_commits_reverse_fill_row(make_gui_mock) -> None:
    state = _build_reverse_fill_state()
    assert isinstance(state.config, ExecutionConfig)
    state.acquire_reverse_fill_sample("Worker-1")
    gui = make_gui_mock("on_random_ip_submission")
    assert RunStopPolicy(state.config, state, gui).record_success(
        threading.Event(), thread_name="Worker-1"
    )
    assert state.reverse_fill_runtime is not None
    assert 1 in state.reverse_fill_runtime.committed_row_numbers


def test_record_failure_stops_when_reverse_fill_sample_is_exhausted() -> None:
    state = _build_reverse_fill_state(count=2, cur_num=1)
    assert isinstance(state.config, ExecutionConfig)
    state.acquire_reverse_fill_sample("Worker-9")
    state.commit_reverse_fill_sample("Worker-9")
    state.acquire_reverse_fill_sample("Worker-1")
    policy, stop_signal = RunStopPolicy(state.config, state), threading.Event()
    assert not policy.record_failure(
        stop_signal, thread_name="Worker-1", failure_reason=FailureReason.FILL_FAILED
    )
    assert not stop_signal.is_set()
    state.acquire_reverse_fill_sample("Worker-1")
    assert policy.record_failure(
        stop_signal, thread_name="Worker-1", failure_reason=FailureReason.FILL_FAILED
    )
    assert state.reverse_fill_runtime is not None
    assert stop_signal.is_set() and 2 in state.reverse_fill_runtime.discarded_row_numbers
    assert state.get_terminal_stop_snapshot()[0] == "reverse_fill_exhausted"
