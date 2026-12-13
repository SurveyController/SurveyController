from __future__ import annotations

import asyncio
import threading
from collections import deque
from concurrent.futures import Future
from threading import Event
from types import SimpleNamespace

import pytest
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta
from surveycore.providers.errors import SurveyPausedError

from CI.unit_tests.application.fakes import (
    FakeEngine,
    Harness,
    make_parse_fail,
    make_parse_ok,
    make_parse_service,
    prepare,
)
from software.application.errors import ProxyAuthenticationError
from software.application.events import ApplicationEventType, event_payload
from software.application.interactions import InteractionKind, InteractionRequest
from software.application.run_parts import runtime_shutdown
from software.core.config.schema import RuntimeConfig
from software.core.engine.execution_artifacts import (
    PreparedExecutionArtifacts,
    RuntimePreparationError,
)
from software.core.task import ExecutionConfig, ProxyLease


def _raise_dispatcher_closed(_callback):
    raise RuntimeError("dispatcher closed")


def test_start_pause_resume_stop_and_close():
    with Harness() as harness:
        harness.start()
        service = harness.service
        assert service.running
        assert harness.state.get_runtime_snapshot()["progress"]["target"] == 3
        config, state, bridge = harness.engine.starts[0]
        assert config.num_threads == 2
        assert bridge is service.runtime_port
        assert state is service._execution_state
        service.start_run(RuntimeConfig())
        assert len(harness.engine.starts) == 1
        service.pause_run("等待继续")
        assert harness.state.get_runtime_snapshot()["phase"] == "paused"
        assert harness.engine.pause_calls == ["等待继续"]
        service.resume_run()
        assert harness.state.get_runtime_snapshot()["phase"] == "running"
        assert not bridge.is_paused()
        service.stop_run()
        assert service.stop_event.is_set()
        assert harness.engine.stop_calls == 1
        assert harness.state.get_runtime_snapshot()["phase"] == "stopping"
        harness.finish(category="user_stopped")
        assert harness.state.get_runtime_snapshot()["phase"] == "finished"
    assert harness.engine.shutdown_calls


@pytest.mark.parametrize(
    "preparation_error", [RuntimePreparationError("配置无效"), ValueError("损坏")]
)
def test_preparation_failure_never_starts_engine(preparation_error):
    def fail(*_args, **_kwargs):
        raise preparation_error

    with Harness(fail) as harness:
        harness.start()
        snapshot = harness.state.get_runtime_snapshot()
        assert snapshot["phase"] == "failed"
        assert snapshot["terminal_stop"]["category"] == "run_preparation_failed"
        assert not snapshot["initialization"]["active"]
        assert not harness.engine.starts
        assert harness.events[-1].type == "run_failed"


def test_engine_initialization_failure_resets_state():
    with Harness() as harness:
        harness.engine.start_error = RuntimeError("engine init")
        harness.start()
        assert (
            harness.state.get_runtime_snapshot()["terminal_stop"]["category"]
            == "engine_start_failed"
        )
        assert not harness.service.running
        assert harness.service.stop_event.is_set()


def test_stop_during_preparation_ignores_late_result():
    entered, release = Event(), Event()

    def slow_prepare(config, **kwargs):
        entered.set()
        assert release.wait(2)
        return prepare(config, **kwargs)

    with Harness(slow_prepare) as harness:
        try:
            harness.service.start_run(RuntimeConfig())
            assert entered.wait(2)
            harness.service.stop_run()
            assert (
                harness.state.get_runtime_snapshot()["terminal_stop"]["category"] == "user_stopped"
            )
            release.set()
            harness.service._init_gate_thread.join(2)
            harness.drain()
            assert not harness.engine.starts
            assert not harness.service.is_initializing()
        finally:
            release.set()


def test_target_completion_publishes_semantic_snapshot_and_completion_event():
    with Harness() as harness:
        harness.start()
        harness.service._execution_state.cur_num = 3
        harness.finish()
        harness.service.emit_status_snapshot()
        snapshot = harness.state.get_runtime_snapshot()
        assert snapshot["phase"] == "finished"
        assert snapshot["progress"]["current"] == 3
        assert snapshot["terminal_stop"]["category"] == "target_reached"
        assert "status_text" not in snapshot
        assert "text" not in snapshot["initialization"]
        assert harness.requests == []
        assert harness.events[-1].type == "run_finished"


@pytest.mark.parametrize(
    "category,reason",
    [("runtime_failed", "other"), ("ai_unstable", ""), ("submission_verification", "")],
)
def test_failure_stop_preserves_engine_reason_without_feedback_request(category, reason):
    with Harness() as harness:
        harness.start()
        harness.service._execution_state.cur_fail = 5
        harness.finish(category=category, reason=reason)
        snapshot = harness.state.get_runtime_snapshot()
        assert snapshot["phase"] == "failed"
        assert snapshot["progress"]["consecutive_failures"] == 5
        assert snapshot["terminal_stop"]["failure_reason"] == reason
        harness.service._emit_terminal_notice_if_needed()
        assert harness.requests == []
        expected = {
            "ai_unstable": ApplicationEventType.AI_UNSTABLE,
            "submission_verification": ApplicationEventType.SUBMISSION_VERIFICATION_REQUIRED,
        }.get(category)
        if expected is not None:
            assert harness.events[-1].type == expected


def test_engine_future_failure_is_not_reported_as_success():
    with Harness() as harness:
        harness.start()
        harness.finish(category="", error=RuntimeError("engine crashed"))
        snapshot = harness.state.get_runtime_snapshot()
        assert snapshot["phase"] == "failed"
        assert snapshot["terminal_stop"]["category"] == "engine_failed"
        assert harness.events[0].payload["code"] == "engine_failed"


def test_close_cancels_interactions():
    harness = Harness()
    reply = harness.interactions.request(
        InteractionRequest.create(InteractionKind.QUOTA, "random_ip_required")
    )
    harness.close()
    assert reply.result(timeout=0) is False
    harness.service.shutdown_for_close(0)


def test_shutdown_requests_engine_close_before_joining_engine_thread(monkeypatch):
    order = []

    class EngineThread(threading.Thread):
        def __init__(self):
            super().__init__(name="AsyncRuntimeEngine")
            self.alive = True

        def is_alive(self):
            return self.alive

        def join(self, timeout=None):
            order.append("join")

    thread, engine = EngineThread(), FakeEngine()
    engine.thread = thread
    monkeypatch.setattr(runtime_shutdown, "collect_shutdown_threads", lambda _service: [thread])
    original_shutdown = engine.shutdown

    def shutdown(*, timeout=5.0):
        order.append("shutdown")
        thread.alive = False
        original_shutdown(timeout=timeout)

    engine.shutdown = shutdown
    harness = Harness()
    harness.service._async_engine_client = engine
    harness.service.worker_threads = [thread]
    try:
        assert runtime_shutdown.shutdown_for_close(harness.service, timeout_seconds=0.05)
        assert order[0] == "shutdown"
        assert "join" not in order
    finally:
        harness.drain()


@pytest.mark.asyncio
@pytest.mark.parametrize("quota_error", [False, True])
async def test_random_ip_loading_covers_account_and_quota_check(monkeypatch, quota_error):
    harness = Harness()
    service, gateway = harness.service, harness.service._proxy_gateway
    pending = Future()
    account_wait, quota_wait, account_ready, quota_ready = (asyncio.Event() for _ in range(4))
    task = None

    async def connect():
        account_wait.set()
        await account_ready.wait()
        return SimpleNamespace(total_quota=5, used_quota=1)

    async def sync_quota():
        quota_wait.set()
        await quota_ready.wait()
        if quota_error:
            raise ProxyAuthenticationError("同步额度失败")
        return {"remaining_quota": 4, "total_quota": 5}

    def submit(_name, operation):
        nonlocal task
        task = asyncio.create_task(operation())
        return pending

    monkeypatch.setattr(gateway, "is_custom_api_active", lambda: False)
    monkeypatch.setattr(gateway, "ensure_authenticated_session", connect)
    monkeypatch.setattr(gateway, "sync_quota_snapshot", sync_quota)
    monkeypatch.setattr(harness.engine, "submit_ui_task", submit)
    monkeypatch.setattr(service, "refresh_random_ip_counter", lambda: None)

    try:
        assert service.request_toggle_random_ip(True)
        await asyncio.wait_for(account_wait.wait(), timeout=2)
        harness.drain()
        assert (
            harness.state.get_runtime_snapshot()["random_ip"]["loading_stage"]
            == "connecting_account"
        )
        assert not service.request_toggle_random_ip(False)

        account_ready.set()
        await asyncio.wait_for(quota_wait.wait(), timeout=2)
        harness.drain()
        assert harness.state.get_runtime_snapshot()["random_ip"]["loading_stage"] == "syncing_quota"
        assert all(snapshot["random_ip"]["loading"] for snapshot in harness.snapshots)

        quota_ready.set()
        assert task is not None
        pending.set_result(await asyncio.wait_for(task, timeout=2))
        harness.drain()
        snapshot = harness.state.get_runtime_snapshot()
        assert snapshot["settings"]["random_ip_enabled"] is not quota_error
        assert not snapshot["random_ip"]["loading"]
        assert snapshot["random_ip"]["total_quota"] == 5
    finally:
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        harness.close()


@pytest.mark.asyncio
async def test_random_ip_connection_without_legacy_account_does_not_open_redeem_form():
    harness = Harness()

    async def no_legacy_account():
        raise ProxyAuthenticationError("not_authenticated")

    harness.service._proxy_gateway.ensure_authenticated_session = no_legacy_account
    pending = asyncio.create_task(
        harness.service._ensure_random_ip_ready_async(harness.service.adapter)
    )
    try:
        assert await asyncio.wait_for(pending, timeout=2) is False
        assert not any(request.kind == InteractionKind.QUOTA for request in harness.requests)
    finally:
        harness.close()
        await asyncio.gather(pending, return_exceptions=True)


def test_parse_success_failure_invalid_url_and_engine_submission_failure(caplog):
    service, state, engine = make_parse_service()
    for bad_url, code in [
        ("", "url_required"),
        ("https://example.com", "url_unsupported"),
        ("0 ?", "url_unsupported"),
    ]:
        service.parse_survey(bad_url)
        assert state.get_survey_snapshot()["error_code"] == code
    assert not hasattr(engine, "parsed_url")

    demo_url = "https://v.wjx.cn/vm/demo.aspx"
    service.parse_survey(demo_url)
    engine.parse_future.set_result(
        make_parse_ok(
            SurveyDefinition(title="Demo", provider="wjx", questions=[], allow_weixin=True)
        )
    )
    assert state.get_survey_snapshot()["survey_title"] == "Demo"
    assert state.get_survey_snapshot()["allow_weixin"] is True

    engine.parse_future = Future()
    service.parse_survey(demo_url)
    failure = SurveyPausedError("问卷已暂停")
    engine.parse_future.set_result(make_parse_fail(failure))
    snap = state.get_survey_snapshot()
    assert (snap["parse_error"], snap["allow_weixin"], snap["error_code"]) == (
        "问卷已暂停",
        None,
        "survey_unavailable",
    )
    assert any("category=unavailable" in record.message for record in caplog.records)
    assert failure.__notes__ == ["provider=wjx; category=unavailable"]

    engine.parse_future = Future()
    service.parse_survey(demo_url)
    engine.parse_future.set_exception(RuntimeError("unavailable"))
    assert state.get_survey_snapshot()["parse_error"] == "unavailable"
    assert state.get_survey_snapshot()["error_code"] == "parse_failed"

    engine.parse_error = RuntimeError("not initialized")
    service.parse_survey(demo_url)
    assert state.get_survey_snapshot()["phase"] == "error"


@pytest.mark.parametrize(
    "provider,url",
    [("wjx", "https://v.wjx.cn/vm/demo.aspx"), ("qq", "https://wj.qq.com/s2/123456/Abcd")],
)
def test_parse_filters_descriptions_and_updates_provider(provider, url):
    service, state, engine = make_parse_service()
    questions = [
        SurveyQuestionMeta(num=1, title="Q1", type_code="3", options=2, provider=provider),
        SurveyQuestionMeta(num=2, title="说明", is_description=True, provider=provider),
    ]
    service.parse_survey(url)
    engine.parse_future.set_result(
        make_parse_ok(SurveyDefinition(provider=provider, title="问卷", questions=questions))
    )
    snap = state.get_survey_snapshot()
    assert len(snap["questions_info"]) == 1 and snap["questions_info"][0].title == "Q1"
    assert len(snap["question_entries"]) == 1
    assert state.get_runtime_snapshot()["settings"]["survey_provider"] == provider

    engine.parse_future = Future()
    service.parse_survey(url)
    engine.parse_future.set_exception(SurveyPausedError("暂停中"))
    assert state.get_survey_snapshot()["parse_error"] == "暂停中"


def test_parse_builds_multilevel_dropdown_entry_from_provider_metadata():
    service, state, engine = make_parse_service()
    options = ["省‐市‐区A", "省‐市‐区B"]
    question = SurveyQuestionMeta(
        num=1,
        title="地区",
        type_code="7",
        provider="wjx",
        provider_type="multilevel_dropdown",
        options=2,
        option_texts=options,
        provider_page_raw={"submit_values": options, "level_labels": ["省", "市", "区"]},
    )
    service.parse_survey("https://v.wjx.cn/vm/demo.aspx")
    engine.parse_future.set_result(
        make_parse_ok(SurveyDefinition(provider="wjx", title="问卷", questions=[question]))
    )
    snap = state.get_survey_snapshot()
    entry, info = snap["question_entries"][0], snap["questions_info"][0]
    assert (entry.question_type, entry.option_count, entry.probabilities, entry.custom_weights) == (
        "multilevel_dropdown",
        2,
        -1,
        None,
    )
    assert info.option_texts == options
    assert info.provider_page_raw["submit_values"] == options


def test_preparation_dispatch_failure_still_applies_prepared_run():
    with Harness() as harness:
        harness.service._dispatch_async = _raise_dispatcher_closed
        harness.service.start_run(RuntimeConfig())
        harness.service._init_gate_thread.join(2)
        assert harness.state.get_runtime_snapshot()["phase"] == "running"
        assert harness.engine.starts
        assert harness.service.running


def test_prepared_config_is_cloned_before_injecting_proxy_leases():
    with Harness() as harness:
        template = ExecutionConfig(random_proxy_ip_enabled=True, single_prob=[[1.0, 0.0]])
        harness.service._prepared_execution_artifacts = PreparedExecutionArtifacts(
            execution_config_template=template,
            survey_provider="wjx",
            question_entries=[],
            questions_info=[],
            reverse_fill_spec=None,
        )
        lease = ProxyLease(address="127.0.0.1:8080")
        config, state = harness.service._prepare_engine_state([lease])
        assert config is not template
        assert config.proxy_ip_pool == deque([lease])
        assert state.config is config
        template.single_prob[0][0] = 0.0
        assert config.single_prob[0][0] == 1.0


def test_run_completion_dispatch_failure_preserves_business_terminal_state():
    with Harness() as harness:
        harness.start()
        harness.drain()
        delivered = len(harness.snapshots)
        harness.service._dispatch_async = _raise_dispatcher_closed
        harness.finish()
        snapshot = harness.state.get_runtime_snapshot()
        assert snapshot["phase"] == "finished"
        assert snapshot["terminal_stop"]["category"] == "target_reached"
        assert not harness.service.running
        assert len(harness.snapshots) == delivered
        assert harness.events == []


def test_close_drops_queued_proxy_state_and_ui_events():
    harness = Harness()
    harness.service.apply_runtime_patch({"random_ip": {"used_quota": 9}})
    harness.service.emit_event(event_payload("run_finished"))
    harness.close()
    assert harness.state.get_runtime_snapshot()["random_ip"]["used_quota"] == 0
    assert harness.events == []
    assert harness.snapshots == []


def test_parse_dispatch_failure_applies_result_and_close_rejects_later_results():
    service, state, engine = make_parse_service(dispatch_async=_raise_dispatcher_closed)
    service.parse_survey("https://v.wjx.cn/vm/demo.aspx")
    engine.parse_future.set_result(
        make_parse_ok(SurveyDefinition(provider="wjx", title="late", questions=[]))
    )
    assert state.get_survey_snapshot()["phase"] == "ready"
    engine.parse_future = Future()
    service.parse_survey("https://v.wjx.cn/vm/demo.aspx")
    service.close()
    assert engine.parse_future.cancelled()
    assert state.get_survey_snapshot()["phase"] == "parsing"
