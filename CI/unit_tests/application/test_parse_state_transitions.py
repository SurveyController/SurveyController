from __future__ import annotations

from concurrent.futures import Future

import pytest
from surveycore.providers.contracts import SurveyDefinition

from CI.unit_tests.application.fakes import (
    FakeEngine,
    FakePreferences,
    make_parse_ok,
    make_parse_service,
)
from software.core.config.schema import RuntimeConfig


@pytest.mark.parametrize("outcome", ["success", "failure", "queued_success", "queued_failure"])
@pytest.mark.parametrize("entry_point", ["service", "controller"])
def test_loading_config_rejects_previous_parse_results(outcome, entry_point, qtbot):
    engine, callbacks, controller = FakeEngine(), [], None
    if entry_point == "controller":
        from software.app.bootstrap import create_application_dependencies
        from software.ui.controller.run_controller import RunController

        controller = RunController(
            dependencies=create_application_dependencies(
                runtime_engine=engine, preference_store=FakePreferences()
            )
        )
        service, state, hydrate = (
            controller._parse_service,
            controller._state_store,
            controller.hydrate_from_config,
        )
        service._dispatch_async = callbacks.append
    else:
        service, state, _ = make_parse_service(engine=engine, dispatch_async=callbacks.append)
        hydrate = service.hydrate_from_config

    service.parse_survey("https://v.wjx.cn/vm/previous.aspx")
    assert engine.parse_future.set_running_or_notify_cancel()

    def complete_parse():
        if outcome.endswith("success"):
            engine.parse_future.set_result(
                make_parse_ok(SurveyDefinition(title="旧问卷", provider="wjx", questions=[]))
            )
        else:
            engine.parse_future.set_exception(RuntimeError("旧问卷解析失败"))

    if outcome.startswith("queued_"):
        complete_parse()
        assert len(callbacks) == 1
    hydrate(
        RuntimeConfig(
            url="https://wj.qq.com/s2/loaded-config",
            survey_title="载入的问卷",
            survey_provider="qq",
        )
    )
    expected_survey, expected_runtime = state.get_survey_snapshot(), state.get_runtime_snapshot()
    if not outcome.startswith("queued_"):
        complete_parse()
    for cb in callbacks:
        cb()

    assert state.get_survey_snapshot() == expected_survey
    assert state.get_runtime_snapshot() == expected_runtime
    service.close()
    if controller is not None:
        controller._command_service.shutdown_for_close(0)


def test_loading_config_cancels_pending_parse_and_allows_new_parse():
    service, state, engine = make_parse_service()
    service.parse_survey("https://v.wjx.cn/vm/previous.aspx")
    pending = engine.parse_future
    service.hydrate_from_config(RuntimeConfig(url="https://v.wjx.cn/vm/loaded.aspx"))
    assert pending.cancelled()
    assert state.get_survey_snapshot()["url"] == "https://v.wjx.cn/vm/loaded.aspx"

    engine.parse_future = Future()
    service.parse_survey("https://v.wjx.cn/vm/current.aspx")
    engine.parse_future.set_result(
        make_parse_ok(SurveyDefinition(title="当前问卷", provider="wjx", questions=[]))
    )
    snap = state.get_survey_snapshot()
    assert (snap["phase"], snap["url"], snap["survey_title"]) == (
        "ready",
        "https://v.wjx.cn/vm/current.aspx",
        "当前问卷",
    )
    service.close()


@pytest.mark.parametrize(
    ("user_input", "expected_url"),
    [
        ("  WWW.WJX.CN/vm/current.aspx  ", "https://www.wjx.cn/vm/current.aspx"),
        ("wj.qq.com/s2/123/Abc", "https://wj.qq.com/s2/123/Abc"),
        ("www.credamo.com/s/demo/", "https://www.credamo.com/answer.html#/s/demo/"),
    ],
)
def test_parse_survey_dispatches_supported_links_in_canonical_form(user_input, expected_url):
    service, state, engine = make_parse_service()
    service.parse_survey(user_input)
    assert engine.parsed_url == expected_url
    snap = state.get_survey_snapshot()
    assert (snap["phase"], snap["url"]) == ("parsing", expected_url)
    service.close()
