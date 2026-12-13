from __future__ import annotations

import asyncio
import threading
import time

import pytest

from software.core.task import ExecutionState, ProxyLease


@pytest.mark.parametrize("set_stop", [False, True])
def test_wait_for_runtime_change_sync_and_async(set_stop: bool) -> None:
    state = ExecutionState()
    stop_signal = threading.Event() if set_stop else None
    result: dict[str, bool] = {}

    worker = threading.Thread(
        target=lambda: result.setdefault(
            "sync", state.wait_for_runtime_change(stop_signal=stop_signal, timeout=1.0)
        )
    )
    worker.start()
    time.sleep(0.05)
    if stop_signal is not None:
        stop_signal.set()
    state.notify_runtime_change()
    worker.join(timeout=1.0)
    assert not worker.is_alive() and result["sync"] is set_stop

    async def _run_async() -> bool:
        s = ExecutionState()
        sig = threading.Event() if set_stop else None
        waiter = asyncio.create_task(
            s.wait_for_runtime_change_async(stop_signal=sig, wait_seconds=1.0)
        )
        await asyncio.sleep(0)
        if sig is not None:
            sig.set()
        s.notify_runtime_change()
        return await waiter

    assert asyncio.run(_run_async()) is set_stop


def test_register_and_unregister_proxy_waiter_stays_consistent_under_concurrency() -> None:
    state, barrier = ExecutionState(), threading.Barrier(8)

    def _worker() -> None:
        barrier.wait()
        for _ in range(50):
            state.register_proxy_waiter()
            time.sleep(0.001)
            state.unregister_proxy_waiter()

    threads = [threading.Thread(target=_worker, name=f"ProxyWaiter-{i}") for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)
    assert all(not t.is_alive() for t in threads) and state.proxy_waiting_threads == 0


def test_reserve_joint_sample_returns_unique_values_under_concurrency() -> None:
    state, barrier, lock = ExecutionState(), threading.Barrier(5), threading.Lock()
    results: dict[str, int | None] = {}

    def _worker(name: str) -> None:
        barrier.wait()
        val = state.reserve_joint_sample(3, thread_name=name)
        with lock:
            results[name] = val

    threads = [threading.Thread(target=_worker, args=(f"Worker-{i}",)) for i in range(1, 6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)
    acquired = [v for v in results.values() if v is not None]
    assert (
        len(acquired) == 3
        and len(set(acquired)) == 3
        and sum(v is None for v in results.values()) == 2
    )


def test_joint_sample_quota_status_distinguishes_allocated_from_exhausted() -> None:
    state = ExecutionState()
    assert not state.is_joint_sample_quota_exhausted(2)
    assert state.reserve_joint_sample(2, thread_name="Worker-1") == 0
    assert not state.is_joint_sample_quota_exhausted(2)
    state.commit_joint_sample("Worker-1")
    assert not state.is_joint_sample_quota_exhausted(2)
    assert state.reserve_joint_sample(2, thread_name="Worker-2") == 1
    assert not state.is_joint_sample_quota_exhausted(2)
    state.commit_joint_sample("Worker-2")
    assert state.is_joint_sample_quota_exhausted(2)


def test_expire_stale_joint_sample_reservations_skips_answering_threads() -> None:
    state, released_reverse = ExecutionState(), []
    state.release_reverse_fill_sample = lambda tn, *, requeue=True: released_reverse.append(
        (tn, requeue)
    )
    assert state.reserve_joint_sample(2, thread_name="Worker-1") == 0
    assert state.reserve_joint_sample(2, thread_name="Worker-2") == 1
    assert state.mark_joint_sample_answering("Worker-2")
    state.joint_reserved_sample_started_at_by_thread["Worker-1"] = 1.0
    state.joint_reserved_sample_started_at_by_thread["Worker-2"] = 1.0
    assert state.expire_stale_joint_sample_reservations(0.001) == 1
    assert state.peek_reserved_joint_sample("Worker-1") is None
    assert state.peek_reserved_joint_sample("Worker-2") == 1
    assert released_reverse == [("Worker-1", True)]


def test_release_proxy_in_use_notifies_waiting_threads() -> None:
    state, result = ExecutionState(), {}
    state.mark_proxy_in_use("Worker-1", ProxyLease(address="http://1.1.1.1:8000"))
    worker = threading.Thread(
        target=lambda: result.setdefault("value", state.wait_for_runtime_change(timeout=1.0))
    )
    worker.start()
    time.sleep(0.05)
    released = state.release_proxy_in_use("Worker-1")
    worker.join(timeout=1.0)
    assert released is not None and not worker.is_alive() and not result["value"]
    with state.lock:
        assert state.active_proxy_addresses_locked() == set()


def test_mark_terminal_stop_preserves_first_value_until_explicit_overwrite() -> None:
    state, barrier = ExecutionState(), threading.Barrier(4)
    state.mark_terminal_stop("first", failure_reason="a", message="first-message")

    def _worker(idx: int) -> None:
        barrier.wait()
        state.mark_terminal_stop(
            f"other-{idx}", failure_reason=f"b-{idx}", message=f"message-{idx}"
        )

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=1.0)
    assert state.get_terminal_stop_snapshot() == ("first", "a", "first-message")
    state.mark_terminal_stop("forced", failure_reason="c", message="forced-message", overwrite=True)
    assert state.get_terminal_stop_snapshot() == ("forced", "c", "forced-message")


def test_snapshot_thread_progress_clamps_step_and_sorts_unknown_threads_last() -> None:
    state = ExecutionState()
    state.update_thread_step("Worker-2", 99, 3, status_text="running", running=True)
    state.update_thread_status("Worker-?", "waiting", running=False)
    state.update_thread_step("Worker-1", 1, 4, status_text="step", running=True)
    rows = state.snapshot_thread_progress()
    assert [r["thread_name"] for r in rows] == ["Worker-1", "Worker-2", "Worker-?"]
    assert (rows[1]["step_current"], rows[1]["step_total"], rows[1]["step_percent"]) == (3, 3, 100)
