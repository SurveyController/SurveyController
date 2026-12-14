from threading import Event

import pytest
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.application.fakes import Harness, make_parse_service
from software.application.models import RuntimeSnapshot
from software.application.run_plan import prepare_run_config
from software.application.run_state_store import RunLifecycleState, RunStateStore
from software.core.config.schema import RuntimeConfig
from software.core.engine.run_phases import PauseReason
from software.io.config.store import load_config, save_config

pytestmark = pytest.mark.integration


def test_lifecycle_pause_and_resume_update_reason_atomically() -> None:
    lifecycle = RunLifecycleState()

    lifecycle.pause("代理不可用", PauseReason.PROXY_UNAVAILABLE.value)

    assert (lifecycle.paused, lifecycle.pause_reason, lifecycle.pause_reason_code) == (
        True,
        "代理不可用",
        "proxy_unavailable",
    )

    lifecycle.resume()

    assert (lifecycle.paused, lifecycle.pause_reason, lifecycle.pause_reason_code) == (
        False,
        "",
        "",
    )


def test_run_limits_and_flags_survive_storage_and_preparation(tmp_path):
    file = tmp_path / "plan.json"
    file.write_text(
        '{"threads":-5,"target":-3,"submit_interval":[8,-6],"max_submit_attempts":1,"fail_stop_enabled":"false","pause_on_aliyun_captcha":"0","reliability_mode_enabled":"off"}',
        encoding="utf-8",
    )
    save_config(load_config(file, strict=True), file)
    restored = prepare_run_config(load_config(file, strict=True))
    assert (restored.max_submit_attempts, restored.target, restored.threads) == (1, 1, 1)
    assert restored.submit_interval == (8, 8)
    assert not any(
        (
            restored.fail_stop_enabled,
            restored.pause_on_aliyun_captcha,
            restored.reliability_mode_enabled,
        )
    )


@pytest.mark.parametrize("url", ["", "https://example.com", None])
def test_reset_clears_survey_and_schedule(url):
    service, state, _ = make_parse_service()
    state.apply_survey_patch(
        {
            "phase": "scheduled",
            "survey_title": "旧",
            "scheduled_opens_at": "2030-01-01",
            "scheduled_server_offset_seconds": 42,
            "error_code": "survey_not_open",
            "question_entries": [QuestionEntry("text", None)],
            "questions_info": [SurveyQuestionMeta(num=1, title="旧", type_code="1")],
        }
    )
    if url is None:
        service.hydrate_from_config(RuntimeConfig())
    else:
        service.parse_survey(url)
    snap = state.get_survey_snapshot()
    assert snap["error_code"] == (
        "" if url is None else "url_unsupported" if url else "url_required"
    )
    assert not any(
        snap[k]
        for k in (
            "survey_title",
            "scheduled_opens_at",
            "scheduled_server_offset_seconds",
            "questions_info",
            "has_question_entries",
            "question_entries",
        )
    )


def test_snapshot_isolates_empty_and_nested_fields():
    state = RunStateStore()
    state.apply_survey_patch(
        {
            "questions_info": [
                SurveyQuestionMeta(num=1, title="题", type_code="1", option_texts=[], jump_rules=[])
            ],
            "question_entries": [
                QuestionEntry("text", None, location_parts=[], multi_text_blank_int_ranges=[[1, 2]])
            ],
        }
    )
    snap = state.get_survey_snapshot()
    snap["questions_info"][0].option_texts.append("新")
    snap["questions_info"][0].jump_rules.append({})
    snap["question_entries"][0].location_parts.append("新")
    snap["question_entries"][0].multi_text_blank_int_ranges[0].append(3)
    cur = state.get_survey_snapshot()
    assert cur["questions_info"][0].option_texts == []
    assert cur["questions_info"][0].jump_rules == []
    assert cur["question_entries"][0].location_parts == []
    assert cur["question_entries"][0].multi_text_blank_int_ranges == [[1, 2]]


@pytest.mark.parametrize("outcome", [True, False, "exception"])
def test_shutdown_reports_worker_result(monkeypatch, outcome):
    service, started, release = Harness().service, Event(), Event()

    def shutdown(*, timeout_seconds):
        started.set()
        assert release.wait(timeout_seconds)
        if outcome == "exception":
            raise RuntimeError("失败")
        return outcome

    monkeypatch.setattr(service, "shutdown_for_close", shutdown)
    service.request_shutdown_for_close()
    assert started.wait(2)
    service.request_shutdown_for_close()
    assert not service.wait_for_shutdown(0)
    release.set()
    assert service.wait_for_shutdown() is (outcome is True)
    assert service.wait_for_shutdown(0) is (outcome is True)


def test_shutdown_propagates_engine_failure(monkeypatch):
    harness = Harness()
    monkeypatch.setattr(
        harness.engine,
        "shutdown",
        lambda *, timeout: (_ for _ in ()).throw(RuntimeError("关闭失败")),
    )
    assert not harness.service.shutdown_for_close()


def test_runtime_snapshot_owns_nested_patch():
    store = RunStateStore()
    patch: RuntimeSnapshot = {
        "threads": {"rows": [{"values": []}]},
        "progress_kind": {"stage": "start"},
    }
    first = store.apply_runtime_patch(patch)
    original = patch["threads"]["rows"][0]["values"]
    copied = first["threads"]["rows"][0]["values"]
    assert isinstance(original, list) and isinstance(copied, list)
    original.append(1)
    copied.append(2)
    first["progress_kind"]["stage"] = "end"
    snap = store.get_runtime_snapshot()
    assert snap["threads"]["rows"][0]["values"] == []
    assert snap["progress_kind"]["stage"] == "start"


def test_invalid_attempt_limit_is_not_treated_as_unlimited(tmp_path):
    file = tmp_path / "plan.json"
    file.write_text('{"max_submit_attempts":"invalid"}', encoding="utf-8")
    with pytest.raises(ValueError, match="max_submit_attempts"):
        load_config(file, strict=True)
