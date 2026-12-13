from threading import Event

import pytest
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.application.fakes import FakeEngine, Harness
from software.application.run_plan import prepare_run_config
from software.application.run_state_store import RunStateStore
from software.application.survey_parse_service import SurveyParseService
from software.core.config.schema import RuntimeConfig
from software.io.config.store import load_config, save_config


def test_run_limits_and_flags_survive_storage_and_preparation(tmp_path):
    file = tmp_path / "plan.json"
    file.write_text(
        '{"threads":-5,"target":-3,"submit_interval":[8,-6],"max_submit_attempts":1,"fail_stop_enabled":"false","pause_on_aliyun_captcha":"0","reliability_mode_enabled":"off"}',
        encoding="utf-8",
    )
    config = load_config(file, strict=True)
    save_config(config, file)
    restored = prepare_run_config(load_config(file, strict=True))
    assert restored.max_submit_attempts == 1
    assert restored.target == restored.threads == 1
    assert restored.submit_interval == (8, 8)
    assert not restored.fail_stop_enabled
    assert not restored.pause_on_aliyun_captcha
    assert not restored.reliability_mode_enabled


@pytest.mark.parametrize("url", ["", "https://example.com", None])
def test_reset_clears_survey_and_schedule(url):
    state = RunStateStore()
    service = SurveyParseService(
        async_engine_client=FakeEngine(),
        state_store=state,
        emit_event=lambda _: None,
        dispatch_async=lambda f: f(),
    )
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
    snapshot = state.get_survey_snapshot()
    assert snapshot["error_code"] == (
        "" if url is None else "url_unsupported" if url else "url_required"
    )
    assert not snapshot["survey_title"]
    assert not snapshot["scheduled_opens_at"]
    assert not snapshot["scheduled_server_offset_seconds"]
    assert not snapshot["questions_info"]
    assert not snapshot["has_question_entries"]
    assert not snapshot["question_entries"]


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
    snapshot = state.get_survey_snapshot()
    snapshot["questions_info"][0].option_texts.append("新")
    snapshot["questions_info"][0].jump_rules.append({})
    snapshot["question_entries"][0].location_parts.append("新")
    snapshot["question_entries"][0].multi_text_blank_int_ranges[0].append(3)
    current = state.get_survey_snapshot()
    assert current["questions_info"][0].option_texts == []
    assert current["questions_info"][0].jump_rules == []
    assert current["question_entries"][0].location_parts == []
    assert current["question_entries"][0].multi_text_blank_int_ranges == [[1, 2]]


@pytest.mark.parametrize("outcome", [True, False, "exception"])
def test_shutdown_reports_worker_result(monkeypatch, outcome):
    service = Harness().service
    started = Event()
    release = Event()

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

    def fail(*, timeout):
        raise RuntimeError("关闭失败")

    monkeypatch.setattr(harness.engine, "shutdown", fail)
    assert not harness.service.shutdown_for_close()


def test_runtime_snapshot_owns_nested_patch():
    store = RunStateStore()
    patch = {"threads": {"rows": [{"values": []}]}, "progress_kind": {"stage": "start"}}
    first = store.apply_runtime_patch(patch)
    patch["threads"]["rows"][0]["values"].append(1)
    first["threads"]["rows"][0]["values"].append(2)
    first["progress_kind"]["stage"] = "end"
    snapshot = store.get_runtime_snapshot()
    assert snapshot["threads"]["rows"][0]["values"] == []
    assert snapshot["progress_kind"]["stage"] == "start"


def test_invalid_attempt_limit_is_not_treated_as_unlimited(tmp_path):
    file = tmp_path / "plan.json"
    file.write_text('{"max_submit_attempts":"invalid"}', encoding="utf-8")
    with pytest.raises(ValueError, match="max_submit_attempts"):
        load_config(file, strict=True)
