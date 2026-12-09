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
    return lambda **_kwargs: (_ for _ in ()).throw(exc)


def _setup_runner(
    monkeypatch,
    *,
    provider: str = "credamo",
    acquire_values: list[int | None],
    submit_fn=None,
    proxy: str | None = None,
    random_proxy_ip_enabled: bool = False,
):
    url = (
        "https://www.wjx.cn/vm/demo.aspx"
        if provider == "wjx"
        else "https://www.credamo.com/answer.html#/s/demo"
    )
    config = ExecutionConfig(
        url=url, survey_provider=provider, random_proxy_ip_enabled=random_proxy_ip_enabled
    )
    runner, state, ctx, scheduler = _build_runner(config=config)
    scheduler.acquire_values = list(acquire_values)
    if submit_fn is not None:
        monkeypatch.setattr(runner.http_submitter, "submit", submit_fn)
    monkeypatch.setattr(runner, "_prepare_round_context", lambda: asyncio.sleep(0, result=True))
    monkeypatch.setattr(
        runner, "_select_session_proxy_and_ua", lambda: asyncio.sleep(0, result=(proxy, "UA"))
    )
    return config, runner, state, ctx, scheduler


class AsyncRuntimeErrorsTests:
    @pytest.mark.asyncio
    async def test_run_max_submit_attempts_stops_after_single_rejected_attempt(
        self, monkeypatch
    ) -> None:
        attempts = 0

        async def _reject_once(**_kwargs):
            nonlocal attempts
            attempts += 1
            raise ProviderSubmissionRejectedError("提交被拒")

        config = ExecutionConfig(
            url="https://www.wjx.cn/vm/demo.aspx",
            survey_provider="wjx",
            target_num=1,
            num_threads=1,
            fail_threshold=5,
            max_submit_attempts=1,
        )
        runner, state, ctx, scheduler = _build_runner(config=config)
        scheduler.acquire_values = [1, 2, None]
        monkeypatch.setattr(runner.http_submitter, "submit", _reject_once)
        monkeypatch.setattr(runner, "_prepare_round_context", lambda: asyncio.sleep(0, result=True))
        monkeypatch.setattr(
            runner, "_select_session_proxy_and_ua", lambda: asyncio.sleep(0, result=(None, "UA"))
        )

        await runner.run()

        assert attempts == 1
        assert state.submit_attempt_count == 1
        assert ctx.stop_requested() is True
        assert scheduler.release_calls[0]["requeue"] is False

    @pytest.mark.asyncio
    async def test_run_airuntime_error_releases_resources_and_requeues(self, monkeypatch) -> None:
        _, runner, _, _, scheduler = _setup_runner(
            monkeypatch, acquire_values=[5, None], submit_fn=_raise(AIRuntimeError("ai bad"))
        )
        monkeypatch.setattr(
            runner, "_handle_ai_runtime_error", lambda exc: asyncio.sleep(0, result=False)
        )
        release_flags: list[bool] = []
        monkeypatch.setattr(
            runner,
            "_release_round_resources",
            lambda *, requeue_reverse_fill: release_flags.append(requeue_reverse_fill),
        )

        await runner.run()

        assert release_flags == [True]
        assert scheduler.release_calls[0]["requeue"] is True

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
        self, monkeypatch, exc, expected_category, expected_reason
    ) -> None:
        _, runner, state, ctx, scheduler = _setup_runner(
            monkeypatch, provider="wjx", acquire_values=[8], submit_fn=_raise(exc)
        )

        await runner.run()
        await asyncio.sleep(0)

        assert ctx.stop_event.is_set()
        assert scheduler.release_calls[0]["requeue"] is False
        assert state.get_terminal_stop_snapshot()[:2] == (expected_category, expected_reason)

    @pytest.mark.asyncio
    async def test_run_http_transport_error_breaks_when_handler_requests_stop(
        self, monkeypatch
    ) -> None:
        _, runner, state, _, scheduler = _setup_runner(
            monkeypatch,
            acquire_values=[9],
            proxy="http://1.1.1.1:80",
            submit_fn=_raise(runtime_loop.http_client.ConnectTimeout("proxy bad")),
        )
        seen_errors: list[BaseException] = []
        monkeypatch.setattr(
            runner, "_handle_http_transport_error", lambda exc: seen_errors.append(exc) or True
        )

        await runner.run()

        assert len(seen_errors) == 1
        assert state.get_terminal_stop_snapshot()[0] == ""
        assert scheduler.release_calls[0]["requeue"] is False

    @pytest.mark.asyncio
    async def test_run_remote_protocol_error_drops_submission_and_requeues_slot(
        self, monkeypatch
    ) -> None:
        async def submit_after_request_start(**kwargs):
            await kwargs["submit_proxy_lease_factory"]()
            raise runtime_loop.http_client.RemoteProtocolError("server disconnected")

        _, runner, state, _, scheduler = _setup_runner(
            monkeypatch,
            acquire_values=[10, None],
            proxy="http://1.1.1.1:80",
            submit_fn=submit_after_request_start,
        )
        seen_errors: list[BaseException] = []
        release_flags: list[bool] = []
        monkeypatch.setattr(
            runner,
            "_release_round_resources",
            lambda *, requeue_reverse_fill: release_flags.append(requeue_reverse_fill),
        )
        monkeypatch.setattr(
            runner, "_handle_http_transport_error", lambda exc: seen_errors.append(exc) or False
        )

        await runner.run()

        assert seen_errors == []
        assert release_flags == []
        assert scheduler.release_calls[0]["requeue"] is True
        assert runner.stop_policy.failure_calls == []
        assert state.cur_num == 0
        assert state.consecutive_unknown_submissions == 1
        assert state.get_terminal_stop_snapshot()[0] == ""

    @pytest.mark.asyncio
    async def test_run_proxy_error_requeues_without_unknown_result(self, monkeypatch) -> None:
        async def failing_post(*_args, **_kwargs):
            raise runtime_loop.http_client.ProxyError("631 Internal Server Error")

        async def submit_via_proxy(**kwargs):
            await kwargs["submit_proxy_lease_factory"]()
            return await post_submission(failing_post, config.url)

        config, runner, state, _, scheduler = _setup_runner(
            monkeypatch,
            provider="wjx",
            acquire_values=[10, None],
            submit_fn=submit_via_proxy,
            random_proxy_ip_enabled=True,
        )
        config.proxy_ip_pool.append(ProxyLease(address="http://1.1.1.1:80", source="unit"))
        seen_errors: list[BaseException] = []
        release_flags: list[bool] = []
        monkeypatch.setattr(
            runner, "_handle_http_transport_error", lambda exc: seen_errors.append(exc) or False
        )
        monkeypatch.setattr(
            runner,
            "_release_round_resources",
            lambda *, requeue_reverse_fill: release_flags.append(requeue_reverse_fill),
        )

        await runner.run()

        assert len(seen_errors) == 1
        assert isinstance(seen_errors[0], runtime_loop.SubmissionConnectionError)
        assert isinstance(seen_errors[0].__cause__, runtime_loop.http_client.ProxyError)
        assert release_flags == [True]
        assert scheduler.release_calls[0]["requeue"] is True
        assert scheduler.release_calls[0]["delay_seconds"] > 0
        assert state.get_terminal_stop_snapshot()[0] == ""

    @pytest.mark.asyncio
    async def test_run_generic_exception_records_failure_and_requeues(self, monkeypatch) -> None:
        _, runner, _, _, scheduler = _setup_runner(monkeypatch, acquire_values=[11, None])
        monkeypatch.setattr(
            runner, "_prepare_round_context", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        release_flags: list[bool] = []
        monkeypatch.setattr(
            runner,
            "_release_round_resources",
            lambda *, requeue_reverse_fill: release_flags.append(requeue_reverse_fill),
        )

        await runner.run()

        assert release_flags == [True]
        assert scheduler.release_calls[0]["requeue"] is True
        assert runner.stop_policy.failure_calls[0]["failure_reason"] == FailureReason.FILL_FAILED
