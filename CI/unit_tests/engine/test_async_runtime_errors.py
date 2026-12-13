from __future__ import annotations

import asyncio

import pytest
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderUnavailableAtRuntimeError,
)

import software.core.engine.async_runtime_loop as runtime_loop
from CI.unit_tests.engine.async_runtime_loop_fakes import _build_runner
from software.core.ai.runtime import AIRuntimeError
from software.core.engine.failure_reason import FailureReason
from software.core.task import ExecutionConfig, ProxyLease
from software.network.http.submission import post_submission
from software.providers.contracts import ProviderSubmissionRejectedError


def _raise(exc: BaseException):
    return lambda **_kw: (_ for _ in ()).throw(exc)


def _setup_runner(
    monkeypatch,
    *,
    provider: str = "credamo",
    acquire_values: list[int | None],
    submit_fn=None,
    proxy: str | None = None,
    transport_stop: bool | None = None,
    **config_kwargs,
):
    url = (
        "https://www.wjx.cn/vm/demo.aspx"
        if provider == "wjx"
        else "https://www.credamo.com/answer.html#/s/demo"
    )
    config = ExecutionConfig(url=url, survey_provider=provider, **config_kwargs)
    runner, state, ctx, scheduler = _build_runner(config=config)
    scheduler.acquire_values = list(acquire_values)
    if submit_fn is not None:
        monkeypatch.setattr(runner.http_submitter, "submit", submit_fn)
    monkeypatch.setattr(runner, "_prepare_round_context", lambda: asyncio.sleep(0, result=True))
    monkeypatch.setattr(
        runner, "_select_session_proxy_and_ua", lambda: asyncio.sleep(0, result=(proxy, "UA"))
    )
    release_flags: list[bool] = []
    seen_errors: list[BaseException] = []
    monkeypatch.setattr(
        runner,
        "_release_round_resources",
        lambda *, requeue_reverse_fill: release_flags.append(requeue_reverse_fill),
    )
    if transport_stop is not None:
        monkeypatch.setattr(
            runner,
            "_handle_http_transport_error",
            lambda exc: seen_errors.append(exc) or transport_stop,
        )
    return config, runner, state, ctx, scheduler, release_flags, seen_errors


@pytest.mark.asyncio
async def test_run_max_submit_attempts_stops_after_single_rejected_attempt(monkeypatch) -> None:
    attempts = 0

    async def _reject_once(**_kw):
        nonlocal attempts
        attempts += 1
        raise ProviderSubmissionRejectedError("提交被拒")

    _, runner, state, ctx, scheduler, _, _ = _setup_runner(
        monkeypatch,
        provider="wjx",
        acquire_values=[1, 2, None],
        submit_fn=_reject_once,
        target_num=1,
        num_threads=1,
        fail_threshold=5,
        max_submit_attempts=1,
    )
    await runner.run()
    assert attempts == 1 and state.submit_attempt_count == 1
    assert ctx.stop_requested() is True and scheduler.release_calls[0]["requeue"] is False


@pytest.mark.asyncio
async def test_run_airuntime_error_releases_resources_and_requeues(monkeypatch) -> None:
    _, runner, _, _, scheduler, release_flags, _ = _setup_runner(
        monkeypatch, acquire_values=[5, None], submit_fn=_raise(AIRuntimeError("ai bad"))
    )
    monkeypatch.setattr(
        runner, "_handle_ai_runtime_error", lambda _exc: asyncio.sleep(0, result=False)
    )
    await runner.run()
    assert release_flags == [True] and scheduler.release_calls[0]["requeue"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "expected_category", "expected_reason"),
    [
        (
            SubmissionVerificationRequiredError("请启用随机 IP 后再提交"),
            "submission_verification",
            FailureReason.SUBMISSION_VERIFICATION_REQUIRED.value,
        ),
        (
            SurveyProviderUnavailableAtRuntimeError("问卷已暂停"),
            "survey_provider_unavailable",
            FailureReason.SURVEY_PROVIDER_UNAVAILABLE.value,
        ),
    ],
)
async def test_run_terminal_provider_errors_stop_without_requeue(
    monkeypatch, exc, expected_category, expected_reason
) -> None:
    _, runner, state, ctx, scheduler, _, _ = _setup_runner(
        monkeypatch, provider="wjx", acquire_values=[8], submit_fn=_raise(exc)
    )
    await runner.run()
    await asyncio.sleep(0)
    assert ctx.stop_event.is_set() and scheduler.release_calls[0]["requeue"] is False
    assert state.get_terminal_stop_snapshot()[:2] == (expected_category, expected_reason)


@pytest.mark.asyncio
async def test_run_http_transport_error_breaks_when_handler_requests_stop(monkeypatch) -> None:
    _, runner, state, _, scheduler, _, seen_errors = _setup_runner(
        monkeypatch,
        acquire_values=[9],
        proxy="http://1.1.1.1:80",
        submit_fn=_raise(runtime_loop.http_client.ConnectTimeout("proxy bad")),
        transport_stop=True,
    )
    await runner.run()
    assert len(seen_errors) == 1 and state.get_terminal_stop_snapshot()[0] == ""
    assert scheduler.release_calls[0]["requeue"] is False


@pytest.mark.asyncio
async def test_run_remote_protocol_error_drops_submission_and_requeues_slot(monkeypatch) -> None:
    async def submit_after_start(**kw):
        await kw["submit_proxy_lease_factory"]()
        raise runtime_loop.http_client.RemoteProtocolError("server disconnected")

    _, runner, state, _, scheduler, release_flags, seen_errors = _setup_runner(
        monkeypatch,
        acquire_values=[10, None],
        proxy="http://1.1.1.1:80",
        submit_fn=submit_after_start,
        transport_stop=False,
    )
    await runner.run()
    assert (
        seen_errors == [] and release_flags == [] and scheduler.release_calls[0]["requeue"] is True
    )
    assert runner.stop_policy.failure_calls == [] and state.cur_num == 0
    assert (
        state.consecutive_unknown_submissions == 1 and state.get_terminal_stop_snapshot()[0] == ""
    )


@pytest.mark.asyncio
async def test_run_proxy_error_requeues_without_unknown_result(monkeypatch) -> None:
    async def failing_post(*_a, **_kw):
        raise runtime_loop.http_client.ProxyError("631 Internal Server Error")

    async def submit_via_proxy(**kw):
        await kw["submit_proxy_lease_factory"]()
        return await post_submission(failing_post, config.url)

    config, runner, state, _, scheduler, release_flags, seen_errors = _setup_runner(
        monkeypatch,
        provider="wjx",
        acquire_values=[10, None],
        submit_fn=submit_via_proxy,
        random_proxy_ip_enabled=True,
        transport_stop=False,
    )
    config.proxy_ip_pool.append(ProxyLease(address="http://1.1.1.1:80", source="unit"))
    await runner.run()
    assert len(seen_errors) == 1 and isinstance(
        seen_errors[0], runtime_loop.SubmissionConnectionError
    )
    assert isinstance(seen_errors[0].__cause__, runtime_loop.http_client.ProxyError)
    assert release_flags == [True] and scheduler.release_calls[0]["requeue"] is True
    assert (
        scheduler.release_calls[0]["delay_seconds"] > 0
        and state.get_terminal_stop_snapshot()[0] == ""
    )


@pytest.mark.asyncio
async def test_run_generic_exception_records_failure_and_requeues(monkeypatch) -> None:
    _, runner, _, _, scheduler, release_flags, _ = _setup_runner(
        monkeypatch, acquire_values=[11, None]
    )
    monkeypatch.setattr(
        runner, "_prepare_round_context", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    await runner.run()
    assert release_flags == [True] and scheduler.release_calls[0]["requeue"] is True
    assert runner.stop_policy.failure_calls[0]["failure_reason"] == FailureReason.FILL_FAILED
