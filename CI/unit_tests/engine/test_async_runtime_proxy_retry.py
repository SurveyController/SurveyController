from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from surveycore.providers.errors import SubmissionVerificationRequiredError

import software.core.engine.async_runtime_loop as runtime_loop
from CI.unit_tests.engine.async_runtime_loop_fakes import _build_runner
from software.core.engine.failure_reason import FailureReason
from software.core.task import ExecutionConfig, ProxyLease


def _make_wjx_runner(
    monkeypatch, *, acquire_values=None, submit_fn=None, prepare_fn=None, select_fn=None, **cfg_kw
):
    config = ExecutionConfig(
        url="https://www.wjx.cn/vm/demo.aspx",
        survey_provider="wjx",
        random_proxy_ip_enabled=True,
        **cfg_kw,
    )
    runner, state, ctx, scheduler = _build_runner(config=config)
    if acquire_values is not None:
        scheduler.acquire_values = list(acquire_values)
    if submit_fn is not None:
        monkeypatch.setattr(runner.http_submitter, "submit", submit_fn)
    monkeypatch.setattr(
        runner, "_prepare_round_context", prepare_fn or (lambda: asyncio.sleep(0, result=True))
    )
    monkeypatch.setattr(
        runner,
        "_select_session_proxy_and_ua",
        select_fn or (lambda: asyncio.sleep(0, result=(None, "UA"))),
    )
    return config, runner, state, ctx, scheduler


@pytest.mark.asyncio
async def test_run_random_proxy_enabled_acquires_proxy_only_at_submit(monkeypatch) -> None:
    submit_calls, pre_submit_active = [], []

    async def fake_prepare():
        with state.lock:
            pre_submit_active.append(state.active_proxy_addresses_locked())
        return True

    async def fake_submit(**kw):
        submit_calls.append({**kw, "lease": await kw["submit_proxy_lease_factory"]()})
        return True

    config, runner, state, _, scheduler = _make_wjx_runner(
        monkeypatch,
        acquire_values=[6, None],
        submit_fn=fake_submit,
        prepare_fn=fake_prepare,
        target_num=3,
    )
    config.proxy_ip_pool.append(ProxyLease(address="http://1.1.1.1:80", source="unit"))
    await runner.run()
    assert pre_submit_active == [set()] and submit_calls[0]["proxy_address"] is None
    assert submit_calls[0]["lease"].address == "http://1.1.1.1:80"
    with state.lock:
        assert state.active_proxy_addresses_locked() == set()
    assert scheduler.release_calls[0]["requeue"] is True


@pytest.mark.asyncio
async def test_run_random_proxy_enabled_never_submits_without_proxy(monkeypatch) -> None:
    submit_calls, release_flags = [], []

    async def fake_submit(**kw):
        lease = await kw["submit_proxy_lease_factory"]()
        if not getattr(lease, "address", None):
            raise runtime_loop.SubmitProxyUnavailableError("提交前未获取到随机 IP")
        submit_calls.append(kw)
        return True

    _, runner, _, _, scheduler = _make_wjx_runner(
        monkeypatch, acquire_values=[6, None], submit_fn=fake_submit
    )
    monkeypatch.setattr(
        runtime_loop,
        "acquire_submit_proxy",
        lambda *_a, **_kw: asyncio.sleep(
            0, result=SimpleNamespace(address=None, provider="unknown")
        ),
    )
    monkeypatch.setattr(
        runner,
        "_release_round_resources",
        lambda *, requeue_reverse_fill: release_flags.append(requeue_reverse_fill),
    )
    await runner.run()
    assert (
        submit_calls == []
        and release_flags == [True]
        and scheduler.release_calls[0]["requeue"] is True
    )


@pytest.mark.asyncio
async def test_run_submission_verification_with_random_proxy_retries_next_ip(monkeypatch) -> None:
    def fail_submit(**_kw):
        raise SubmissionVerificationRequiredError("当前随机 IP 已被风控，正在更换随机 IP 重试。")

    async def select_proxy():
        runner.proxy_session.proxy_address = "http://1.1.1.1:80"
        return "http://1.1.1.1:80", "UA"

    _, runner, state, ctx, scheduler = _make_wjx_runner(
        monkeypatch,
        acquire_values=[8, None],
        submit_fn=fail_submit,
        select_fn=select_proxy,
        stop_on_fail_enabled=True,
        fail_threshold=3,
    )
    await runner.run()
    await asyncio.sleep(0)
    assert not ctx.stop_event.is_set() and scheduler.release_calls[0]["requeue"] is True
    with state.lock:
        assert state._is_proxy_in_cooldown_locked("http://1.1.1.1:80")
    call = runner.stop_policy.failure_calls[0]
    assert (
        call["failure_reason"] == FailureReason.SUBMISSION_VERIFICATION_REQUIRED
        and call["status_text"] == "触发验证，换IP"
    )
    assert state.get_terminal_stop_snapshot()[0] == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("error_class", [httpx.ConnectTimeout, httpx.PoolTimeout])
async def test_only_proxy_connection_errors_discard_proxy(monkeypatch, error_class) -> None:
    _, runner, state, _, _ = _make_wjx_runner(monkeypatch)
    proxy_address, discarded = "http://1.1.1.1:80", []
    runner.proxy_session.proxy_address = proxy_address
    monkeypatch.setattr(
        runtime_loop, "_discard_unresponsive_proxy", lambda _s, addr: discarded.append(addr)
    )
    assert (
        runner._handle_http_transport_error(runtime_loop.SubmissionConnectionError(error_class("")))
        is False
    )
    with state.lock:
        assert not state._is_proxy_in_cooldown_locked(proxy_address)
    assert discarded == ([proxy_address] if error_class is httpx.ConnectTimeout else [])
    assert runner.stop_policy.failure_calls[0]["status_text"] == "代理连接失败，等待重试"
