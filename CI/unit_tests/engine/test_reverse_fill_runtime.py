from __future__ import annotations

from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_KIND_CHOICE,
    ReverseFillAnswer,
    ReverseFillSampleRow,
    ReverseFillSpec,
)

from software.core.task import ExecutionConfig, ExecutionState


def _build_state() -> ExecutionState:
    spec = ReverseFillSpec(
        source_path="demo.xlsx",
        selected_format="wjx_sequence",
        detected_format="wjx_sequence",
        start_row=1,
        total_samples=2,
        available_samples=2,
        target_num=2,
        samples=[
            ReverseFillSampleRow(
                data_row_number=i,
                worksheet_row_number=i + 1,
                answers={
                    1: ReverseFillAnswer(
                        question_num=1, kind=REVERSE_FILL_KIND_CHOICE, choice_index=i - 1
                    )
                },
            )
            for i in (1, 2)
        ],
    )
    state = ExecutionState(config=ExecutionConfig(reverse_fill_spec=spec, target_num=2))
    state.initialize_reverse_fill_runtime()
    return state


def test_acquire_commit_requeue_and_discard_reverse_fill_rows() -> None:
    state = _build_state()
    first, second = (
        state.acquire_reverse_fill_sample("Worker-1"),
        state.acquire_reverse_fill_sample("Worker-2"),
    )
    assert first.sample is not None and second.sample is not None
    assert (first.status, first.sample.data_row_number) == ("acquired", 1)
    assert (second.status, second.sample.data_row_number) == ("acquired", 2)
    answer = state.get_reverse_fill_answer(1, "Worker-2")
    assert answer is not None and answer.choice_index == 1
    assert state.get_reverse_fill_answer(1, "Worker-3") is None

    state.commit_reverse_fill_sample("Worker-1")
    assert state.mark_reverse_fill_submission_failed("Worker-2", max_retries=1) == (2, False)
    retried = state.acquire_reverse_fill_sample("Worker-2")
    assert retried.sample is not None
    assert (retried.status, retried.sample.data_row_number) == ("acquired", 2)
    assert state.mark_reverse_fill_submission_failed("Worker-2", max_retries=1) == (2, True)
    assert state.is_reverse_fill_target_unreachable()


def test_disabled_and_release_without_requeue() -> None:
    disabled = ExecutionState(config=ExecutionConfig()).acquire_reverse_fill_sample("Worker-1")
    assert (disabled.status, disabled.message) == ("disabled", "reverse_fill_disabled")

    state = _build_state()
    sample = state.acquire_reverse_fill_sample("Worker-1").sample
    assert sample is not None and sample.data_row_number == 1
    assert state.release_reverse_fill_sample("Worker-1", requeue=False) == 1
    sample = state.acquire_reverse_fill_sample("Worker-2").sample
    assert sample is not None and sample.data_row_number == 2
    assert state.acquire_reverse_fill_sample("Worker-3").status == "exhausted"
