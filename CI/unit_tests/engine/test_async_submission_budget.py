from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import httpx
import pytest
from surveycore.core.engine.async_events import AsyncRunContext
from surveycore.core.engine.async_scheduler import AsyncScheduler

import software.core.engine.async_http_submitter as submitter
from software.core.engine import async_round_resources
from software.core.engine.async_engine import AsyncRuntimeEngine
from software.core.engine.async_runtime_loop import AsyncSlotRunner
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http.submission import post_submission
from software.providers.contracts import (
    ProviderErrorCategory,
    ProviderFailure,
    ProviderSubmissionResult,
)

_LOCAL_URL = "https://www.wjx.cn/vm/local.aspx"
_OK = ProviderSubmissionResult(provider="wjx", submitted=True)


def _make_run(
    *, initial: int = 0, **config_kwargs
) -> tuple[AsyncRuntimeEngine, ExecutionConfig, ExecutionState]:
    config = ExecutionConfig(url=_LOCAL_URL, **config_kwargs)
    return AsyncRuntimeEngine(), config, ExecutionState(config=config, cur_num=initial)


@pytest.mark.parametrize(
    ("target", "workers", "initial", "failures"),
    [(1, 2, 0, 0), (3, 2, 0, 0), (5, 3, 0, 0), (5, 3, 3, 0), (1, 2, 0, 1)],
)
@pytest.mark.asyncio
async def test_submission_budget_bounds_accepted_requests(
    monkeypatch, target: int, workers: int, initial: int, failures: int
) -> None:
    engine, config, state = _make_run(num_threads=workers, target_num=target, initial=initial)
    attempts, accepted = [], []

    async def fill(*_a, **kw):
        await kw["submit_proxy_lease_factory"]()
        idx = len(attempts)
        attempts.append(kw["thread_name"])
        await asyncio.sleep(0)
        if idx < failures:
            raise RuntimeError("本地模拟提交失败")
        accepted.append(kw["thread_name"])
        return _OK

    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    await asyncio.wait_for(engine._run(config=config, state=state), timeout=2.0)
    assert len(accepted) == target - initial and len(attempts) == target - initial + failures
    assert state.cur_num == target and state.get_terminal_stop_snapshot()[0] == "target_reached"
    assert all(not p.running for p in state.thread_progress.values())


@pytest.mark.asyncio
async def test_inflight_successes_are_committed_after_stop(monkeypatch) -> None:
    engine, config, state = _make_run(num_threads=2, target_num=3)
    all_started, release_responses, requests = asyncio.Event(), asyncio.Event(), []

    async def fill(*_a, **kw):
        await kw["submit_proxy_lease_factory"]()
        requests.append(kw["thread_name"])
        if len(requests) == 2:
            all_started.set()
        await release_responses.wait()
        return _OK

    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    run = asyncio.create_task(engine._run(config=config, state=state))
    try:
        await asyncio.wait_for(all_started.wait(), timeout=1.0)
        state.mark_terminal_stop("user_stopped")
        state.stop_event.set()
        assert engine._stop_event is not None
        engine._stop_event.set()
        release_responses.set()
        await asyncio.wait_for(run, timeout=2.0)
    finally:
        release_responses.set()
        if not run.done():
            run.cancel()
        await asyncio.gather(run, return_exceptions=True)
    assert (
        len(requests) == 2
        and state.cur_num == 2
        and state.get_terminal_stop_snapshot()[0] == "user_stopped"
    )


@pytest.mark.asyncio
async def test_connection_timeout_retries_even_with_business_failure_threshold_one(
    monkeypatch,
) -> None:
    engine, config, state = _make_run(
        num_threads=1, target_num=1, stop_on_fail_enabled=True, fail_threshold=1
    )
    attempts = 0

    async def post(url, **_kw):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectTimeout("")
        return httpx.Response(200, request=httpx.Request("POST", url))

    async def fill(*_a, **kw):
        await kw["submit_proxy_lease_factory"]()
        try:
            await post_submission(post, config.url)
        except httpx.TransportError as exc:
            return ProviderSubmissionResult(
                provider="wjx",
                submitted=False,
                failure=ProviderFailure("wjx", ProviderErrorCategory.NETWORK, str(exc), exc),
            )
        return _OK

    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    await asyncio.wait_for(engine._run(config=config, state=state), timeout=5)
    assert (
        attempts == 2
        and state.cur_num == 1
        and state.get_terminal_stop_snapshot()[0] == "target_reached"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcomes", "target", "terminal"),
    [
        ([False, True], 1, "target_reached"),
        ([False] * 6, 2, "submission_result_unknown"),
        ([False] * 4 + [True] + [False] * 4 + [True], 2, "target_reached"),
    ],
)
async def test_unknown_submission_stops_only_after_five_consecutive_drops(
    monkeypatch, outcomes, target, terminal
) -> None:
    engine, config, state = _make_run(
        num_threads=1,
        target_num=target,
        stop_on_fail_enabled=terminal == "target_reached",
        fail_threshold=1,
    )
    attempts, posts = [], []

    async def fill(*_a, **kw):
        await kw["submit_proxy_lease_factory"]()
        outcome = outcomes[len(attempts)]
        attempts.append(outcome)

        async def post(url, **_kw):
            posts.append(outcome)
            if not outcome:
                raise httpx.ReadTimeout("response lost")
            return httpx.Response(200, request=httpx.Request("POST", url))

        await post_submission(post, config.url, stop_signal=kw["stop_signal"])
        return _OK

    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    await asyncio.wait_for(engine._run(config=config, state=state), timeout=2.0)
    assert attempts == (outcomes[:5] if terminal == "submission_result_unknown" else outcomes)
    assert posts == [o for o in attempts for _ in range(1 if o else 4)]
    assert state.cur_num == sum(attempts) and state.get_terminal_stop_snapshot()[0] == terminal


@pytest.mark.asyncio
async def test_unknown_submission_limit_is_shared_by_parallel_slots(monkeypatch) -> None:
    engine, config, state = _make_run(num_threads=2, target_num=10)
    both_started, attempts = asyncio.Event(), []

    async def fill(_c, _s, **kw):
        await kw["submit_proxy_lease_factory"]()
        attempts.append(kw["thread_name"])
        if len(attempts) >= 2:
            both_started.set()
        await both_started.wait()
        raise httpx.ReadTimeout("response lost")

    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    await asyncio.wait_for(engine._run(config=config, state=state), timeout=2.0)
    assert set(attempts) == {"Slot-1", "Slot-2"} and 5 <= len(attempts) <= 6
    assert (
        state.consecutive_unknown_submissions == 5
        and state.get_terminal_stop_snapshot()[0] == "submission_result_unknown"
    )


@pytest.mark.asyncio
async def test_unknown_submission_releases_joint_quota_for_next_round(monkeypatch) -> None:
    engine, config, state = _make_run(target_num=1)
    attempts = []

    async def fill(_c, _s, **kw):
        await kw["submit_proxy_lease_factory"]()
        attempts.append(state.peek_reserved_joint_sample(kw["thread_name"]))
        if len(attempts) == 1:
            raise httpx.ReadTimeout("response lost")
        return _OK

    monkeypatch.setattr(
        async_round_resources,
        "ensure_joint_psychometric_answer_plan",
        lambda _c: SimpleNamespace(sample_count=1),
    )
    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    await asyncio.wait_for(engine._run(config=config, state=state), timeout=2.0)
    assert (
        attempts == [0, 0]
        and state.cur_num == 1
        and state.get_terminal_stop_snapshot()[0] == "target_reached"
    )


def test_stop_wakes_runner_waiting_for_submit_interval(monkeypatch) -> None:
    engine, config, state = _make_run(
        num_threads=1, target_num=2, submit_interval_range_seconds=(60, 60)
    )
    waiting_dispatch, requests, orig_acquire = threading.Event(), [], AsyncScheduler.acquire

    async def acquire(scheduler):
        if state.cur_num == 1:
            waiting_dispatch.set()
        return await orig_acquire(scheduler)

    async def fill(*_a, **kw):
        await kw["submit_proxy_lease_factory"]()
        requests.append(kw["thread_name"])
        return _OK

    monkeypatch.setattr(AsyncScheduler, "acquire", acquire)
    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    try:
        future = engine.start_run(config=config, state=state)
        assert waiting_dispatch.wait(1.0)
        engine.stop_run()
        future.result(timeout=0.2)
    finally:
        engine.shutdown(timeout=0.2)
    assert (
        requests == ["Slot-1"]
        and state.cur_num == 1
        and not state.thread_progress["Slot-1"].running
    )


@pytest.mark.parametrize("cancel_at", ["", "acquire", "cleanup"])
@pytest.mark.asyncio
async def test_dispatch_wait_retires_token_when_stop_or_cancel_wins(monkeypatch, cancel_at) -> None:
    existing_tasks = set(asyncio.all_tasks())
    config = ExecutionConfig(url=_LOCAL_URL, target_num=2)
    state, stop_event = ExecutionState(config=config), asyncio.Event()
    scheduler = AsyncScheduler(concurrency=1)
    runner = AsyncSlotRunner(
        slot_id=1,
        config=config,
        state=state,
        run_context=AsyncRunContext(
            state=state, stop_event=stop_event, pause_event=asyncio.Event()
        ),
        scheduler=scheduler,
    )
    acquired, requests, releases = asyncio.Event(), [], []
    orig_acquire, orig_release, orig_stop_wait = (
        scheduler.acquire,
        scheduler.release,
        stop_event.wait,
    )

    async def acquire():
        token_id = await orig_acquire()
        acquired.set()
        if cancel_at == "acquire":
            task.cancel()
        elif not cancel_at:
            stop_event.set()
        return token_id

    async def wait_for_stop():
        try:
            await orig_stop_wait()
        finally:
            task.cancel()

    async def release(token_id, **kw):
        releases.append((token_id, kw["requeue"]))
        await orig_release(token_id, **kw)

    async def fill(*_a, **kw):
        await kw["submit_proxy_lease_factory"]()
        requests.append(kw["thread_name"])
        return _OK

    monkeypatch.setattr(scheduler, "acquire", acquire)
    monkeypatch.setattr(scheduler, "release", release)
    monkeypatch.setattr(submitter, "fill_survey_http", fill)
    if cancel_at == "cleanup":
        monkeypatch.setattr(stop_event, "wait", wait_for_stop)
    task = asyncio.create_task(runner.run())
    try:
        await asyncio.wait_for(acquired.wait(), timeout=1.0)
        if cancel_at:
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await asyncio.wait_for(task, timeout=0.2)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await scheduler.close()
    assert (
        requests == []
        and releases == [(0, False)]
        and not (set(asyncio.all_tasks()) - existing_tasks)
    )
