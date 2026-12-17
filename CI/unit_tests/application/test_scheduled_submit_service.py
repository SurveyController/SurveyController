from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from typing import TypedDict, Unpack

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta
from surveycore.providers.errors import SurveyNotOpenError, SurveyStoppedError

import software.application.scheduled_submit_service as scheduled_submit_module
from CI.unit_tests.application.fakes import make_parse_fail, make_parse_ok, make_parse_service
from software.application.events import ApplicationEvent
from software.application.run_state_store import RunStateStore
from software.application.scheduled_submit_service import ScheduledSubmitService
from software.core.config.schema import RuntimeConfig
from software.core.engine.runtime_control_port import RuntimeControlPort
from software.core.scheduled_ai_review import (
    ScheduledAIReviewAnswer,
    ScheduledAIReviewIssue,
    ScheduledAIReviewResult,
)
from software.core.scheduled_prefill import ScheduledPrefillMatchReport
from software.core.task import ExecutionConfig, ExecutionState
from software.providers.contracts import ProviderParseResult

_BEIJING_TIME = timezone(timedelta(hours=8))
_DEMO_URL = "https://v.wjx.cn/vm/demo1.aspx"


class _SequenceParseEngine:
    def __init__(self, outcomes: list[ProviderParseResult]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[str] = []
        self.thread: threading.Thread | None = None

    def parse_survey(self, url: str) -> Future[ProviderParseResult]:
        self.calls.append(url)
        future: Future[ProviderParseResult] = Future()
        outcome = self._outcomes.pop(0) if self._outcomes else self._last_outcome
        self._last_outcome = outcome
        future.set_result(outcome)
        return future

    def start_run(
        self,
        config: ExecutionConfig,
        state: ExecutionState,
        *,
        runtime_bridge: RuntimeControlPort | None = None,
    ) -> Future[None]:
        raise AssertionError("Unexpected run start")

    def stop_run(self) -> None:
        raise AssertionError("Unexpected run stop")

    def pause_run(self, reason: str = "") -> None:
        raise AssertionError("Unexpected run pause")

    def resume_run(self) -> None:
        raise AssertionError("Unexpected run resume")

    def submit_ui_task[T](
        self, task_name: str, coro_factory: Callable[[], Coroutine[object, object, T]]
    ) -> Future[T]:
        raise AssertionError("Unexpected UI task")

    def shutdown(self, *, timeout: float = 5.0) -> None:
        raise AssertionError("Unexpected engine shutdown")


class _ReviewCall(TypedDict):
    survey_title: str
    questions_info: list[SurveyQuestionMeta]
    entries: list[QuestionEntry]
    report: ScheduledPrefillMatchReport
    rules: list[dict[str, str]]
    base_config: RuntimeConfig


def _make_definition(
    title: str = "定时抢志愿测试",
    questions: tuple[SurveyQuestionMeta, ...] | None = None,
) -> SurveyDefinition:
    return SurveyDefinition(
        provider="wjx",
        title=title,
        questions=questions
        or (
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=2, title="第一志愿", type_code="3", options=2, option_texts=["宣传部", "技术部"]
            ),
        ),
        allow_weixin=True,
    )


def _setup_scheduled(
    outcomes: list[ProviderParseResult],
    *,
    watch_event: str | None = None,
    dispatch_async: Callable[[Callable[[], None]], None] | None = None,
    ai_reviewer: Callable[..., ScheduledAIReviewResult] | None = None,
    probe_timeout: float | None = None,
):
    engine = _SequenceParseEngine(outcomes)
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    events: list[dict[str, object]] = []
    started_ev = threading.Event()
    watched_ev = threading.Event()

    def _emit(ev: ApplicationEvent) -> None:
        payload = ev.to_dict()
        events.append(payload)
        if watch_event and payload.get("type") == watch_event:
            watched_ev.set()

    def _on_start(cfg: RuntimeConfig) -> None:
        started_configs.append(cfg)
        started_ev.set()

    return (
        ScheduledSubmitService(
            async_engine_client=engine,
            state_store=store,
            start_run_callback=_on_start,
            emit_event=_emit,
            dispatch_async=dispatch_async or (lambda cb: cb()),
            lead_probe_seconds=1.5 if probe_timeout else 1.0,
            probe_interval_seconds=0.05,
            wait_tick_seconds=0.05,
            probe_timeout_after_open_seconds=probe_timeout or 120.0,
            ai_reviewer=ai_reviewer,
        ),
        store,
        engine,
        started_configs,
        events,
        started_ev,
        watched_ev,
    )


def _start_default(
    service: ScheduledSubmitService,
    opens_at: datetime,
    rules: list[dict[str, str]],
    base_config: RuntimeConfig | None = None,
) -> bool:
    return service.start(
        url=_DEMO_URL,
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=rules,
        base_config=base_config or RuntimeConfig(url=_DEMO_URL),
    )


def test_parse_service_distinguishes_not_open_from_stopped():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=10)
    not_open_exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=opens_at)
    not_open_exc.server_time_offset_seconds = 1.25
    not_open_exc.survey_title = "抢志愿报名表"
    engine = _SequenceParseEngine(
        [make_parse_fail(not_open_exc), make_parse_fail(SurveyStoppedError("问卷已停止，无法作答"))]
    )
    service, store, _ = make_parse_service(engine)

    service.parse_survey(_DEMO_URL)
    snap = store.get_survey_snapshot()
    assert snap["phase"] == "scheduled"
    assert snap["error_code"] == "survey_not_open"
    assert snap["scheduled_opens_at"] == opens_at.isoformat()
    assert snap["scheduled_server_offset_seconds"] == 1.25
    assert snap["survey_title"] == "抢志愿报名表"
    assert snap["allow_weixin"] is True

    service.parse_survey("https://v.wjx.cn/vm/demo2.aspx")
    stopped_snap = store.get_survey_snapshot()
    assert stopped_snap["phase"] == "error"
    assert stopped_snap["error_code"] == "survey_unavailable"


def test_scheduled_submit_probes_until_open_and_triggers_single_wechat_submit():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(milliseconds=100)
    outcomes = [
        make_parse_fail(SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=opens_at)),
        make_parse_ok(_make_definition()),
    ]
    service, _, _, started_configs, _, done_ev, _ = _setup_scheduled(outcomes)
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "姓名", "answer": "王五"}, {"keyword": "志愿", "answer": "技术部"}],
        RuntimeConfig(url=_DEMO_URL, target=10, threads=4),
    )
    assert done_ev.wait(timeout=3.0)
    assert len(started_configs) == 1
    cfg = started_configs[0]
    assert (cfg.target, cfg.threads, cfg.allow_weixin) == (1, 1, True)
    assert cfg.random_ua_ratios == {"wechat": 100, "mobile": 0, "pc": 0}
    assert cfg.question_entries[0].texts == ["王五"]
    assert cfg.question_entries[1].custom_weights == [0.0, 100.0]
    assert service.active is False


def test_scheduled_submit_cancel_stops_waiting_cleanly():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=30)
    service, store, _, started_configs, _, _, _ = _setup_scheduled([])
    assert _start_default(service, opens_at, [{"keyword": "姓名", "answer": "张三"}]) is True
    assert service.active is True
    waiting_text = str(store.get_runtime_snapshot()["scheduled"]["status_text"])
    assert waiting_text.startswith("距离开放 ")
    assert "微信" not in waiting_text
    assert "预计" not in waiting_text
    assert service.cancel(emit_stopped=True) is True
    assert service.active is False
    time.sleep(0.08)
    assert started_configs == []
    snap = store.get_runtime_snapshot()
    assert snap["running"] is False
    assert snap["terminal_stop"]["category"] == "user_stopped"


def test_parse_service_non_wjx_not_open_does_not_enter_wjx_scheduled_flow():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=10)
    exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=opens_at)
    service, store, _ = make_parse_service(
        _SequenceParseEngine([make_parse_fail(exc, provider="qq")])
    )
    service.parse_survey("https://wj.qq.com/s2/123456/abcd/")
    snap = store.get_survey_snapshot()
    assert snap["phase"] == "error"
    assert snap["error_code"] == "survey_unavailable"
    assert snap["survey_provider"] == "qq"
    assert snap["allow_weixin"] is None


def test_scheduled_submit_cancel_before_queued_handoff_prevents_start():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    queued: list[Callable[[], None]] = []
    handoff_queued = threading.Event()

    def _queue(cb: Callable[[], None]) -> None:
        queued.append(cb)
        handoff_queued.set()

    service, store, _, started_configs, _, _, _ = _setup_scheduled(
        [make_parse_ok(_make_definition())], dispatch_async=_queue
    )
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "姓名", "answer": "王五"}, {"keyword": "志愿", "answer": "技术部"}],
    )
    assert handoff_queued.wait(timeout=3.0)
    assert service.active is True
    assert service.cancel(emit_stopped=True) is True
    assert service.active is False
    for cb in queued:
        cb()
    assert started_configs == []
    snap = store.get_runtime_snapshot()
    assert snap["running"] is False
    assert snap["terminal_stop"]["category"] == "user_stopped"


def test_scheduled_submit_aborts_when_prefill_rule_cannot_uniquely_match():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition(
        "隐私条款测试",
        (
            SurveyQuestionMeta(
                num=1,
                title="隐私保护条款",
                type_code="3",
                options=2,
                option_texts=["我同意", "我不同意"],
            ),
        ),
    )
    service, _, _, started_configs, events, _, failed_ev = _setup_scheduled(
        [make_parse_ok(definition)], watch_event="run_failed"
    )
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "隐私", "answer": "不同意提交"}],
        RuntimeConfig(url=_DEMO_URL, scheduled_wait_manual_completion=False),
    )
    assert failed_ev.wait(timeout=3.0)
    assert started_configs == []
    assert any(
        ev.get("type") == "run_failed" and "第1题" in str(ev.get("detail", "")) for ev in events
    )


def test_scheduled_submit_returns_to_waiting_when_open_time_postponed(monkeypatch):
    initial_opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    postponed_opens_at = datetime.now(_BEIJING_TIME) + timedelta(hours=1)
    exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=postponed_opens_at)
    clock = {"now": 1000.0}
    monkeypatch.setattr(scheduled_submit_module.time, "monotonic", lambda: clock["now"])
    service, store, engine, _, _, _, _ = _setup_scheduled(
        [make_parse_fail(exc)], probe_timeout=120.0
    )
    assert _start_default(service, initial_opens_at, [])
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        snap = store.get_runtime_snapshot()
        if len(engine.calls) >= 1 and snap["scheduled"]["stage"] == "waiting":
            break
        time.sleep(0.02)
    clock["now"] = 1130.0
    time.sleep(0.12)
    snap = store.get_runtime_snapshot()
    assert len(engine.calls) == 1
    assert snap["scheduled"]["stage"] == "waiting"
    assert snap["scheduled"]["opens_at"] == postponed_opens_at.isoformat()
    assert service.cancel(emit_stopped=True) is True


def test_scheduled_submit_logs_do_not_expose_prefill_answer_values(caplog):
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    service, _, _, _, _, done_ev, _ = _setup_scheduled([make_parse_ok(_make_definition())])
    with caplog.at_level(logging.INFO):
        assert _start_default(
            service,
            opens_at,
            [
                {"keyword": "姓名", "answer": "测试敏感姓名999"},
                {"keyword": "志愿", "answer": "技术部"},
            ],
        )
        assert done_ev.wait(timeout=3.0)
    joined = "\n".join(record.getMessage() for record in caplog.records)
    assert "第1题" in joined
    assert "已命中预填规则" in joined
    assert "测试敏感姓名999" not in joined


def test_scheduled_submit_pauses_for_manual_completion_and_submits_after_fill():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition(
        "含未匹配题的定时问卷",
        (
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(num=2, title="临时口令", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=3, title="意向部门", type_code="3", options=2, option_texts=["宣传部", "技术部"]
            ),
        ),
    )
    service, store, _, started_configs, events, submitted_ev, manual_ev = _setup_scheduled(
        [make_parse_ok(definition)], watch_event="scheduled_manual_completion_required"
    )
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "姓名", "answer": "张三"}, {"keyword": "意向部门", "answer": "部"}],
        RuntimeConfig(
            url=_DEMO_URL, answer_duration=(6, 12), scheduled_wait_manual_completion=True
        ),
    )
    assert manual_ev.wait(timeout=3.0)
    assert started_configs == []
    assert service.active is True
    snap = store.get_runtime_snapshot()
    assert snap["scheduled"]["stage"] == "manual_completion"
    assert snap["paused"] is True
    assert any(
        ev.get("type") == "scheduled_manual_completion_required"
        and ev.get("pending_question_nums") == [2, 3]
        for ev in events
    )
    pending = service.get_pending_manual_completion()
    assert pending is not None
    entries = pending["entries"]
    entries[1].texts, entries[1].text_random_mode = ["SECRET-2026"], "none"
    entries[2].custom_weights = entries[2].probabilities = [0.0, 100.0]
    entries[2].distribution_mode = "custom"
    assert service.submit_manual_completion(entries, skip_answer_duration=True) is True
    assert submitted_ev.wait(timeout=3.0)
    cfg = started_configs[0]
    assert cfg.answer_duration == (0, 0)
    assert cfg.question_entries[0].texts == ["张三"]
    assert cfg.question_entries[1].texts == ["SECRET-2026"]
    assert cfg.question_entries[2].custom_weights == [0.0, 100.0]
    assert service.active is False
    assert service.get_pending_manual_completion() is None


def test_scheduled_submit_manual_completion_deducts_elapsed_answer_duration(monkeypatch):
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition(
        "扣减耗时测试",
        (
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(num=2, title="临时口令", type_code="1", is_text_like=True),
        ),
    )
    clock = {"now": 500.0}
    monkeypatch.setattr(scheduled_submit_module.time, "monotonic", lambda: clock["now"])
    service, _, _, started_configs, _, _, manual_ev = _setup_scheduled(
        [make_parse_ok(definition)], watch_event="scheduled_manual_completion_required"
    )
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "姓名", "answer": "张三"}],
        RuntimeConfig(
            url=_DEMO_URL, answer_duration=(10, 20), scheduled_wait_manual_completion=True
        ),
    )
    assert manual_ev.wait(timeout=3.0)
    pending = service.get_pending_manual_completion()
    assert pending is not None
    entries = pending["entries"]
    entries[1].texts = ["OK"]
    clock["now"] = 506.0
    assert service.submit_manual_completion(entries, skip_answer_duration=False) is True
    assert len(started_configs) == 1
    assert started_configs[0].answer_duration == (4, 14)


def test_scheduled_submit_ai_review_fills_unmatched_and_submits_without_manual_prompt():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    review_calls: list[_ReviewCall] = []

    def fake_reviewer(**kwargs: Unpack[_ReviewCall]) -> ScheduledAIReviewResult:
        review_calls.append(kwargs)
        return ScheduledAIReviewResult(
            approved=True,
            summary="AI 已补全第2题并复核通过",
            answers=(ScheduledAIReviewAnswer(question_num=2, answer="技术部"),),
        )

    service, _, _, started_configs, events, submitted_ev, _ = _setup_scheduled(
        [make_parse_ok(_make_definition())], ai_reviewer=fake_reviewer
    )
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "姓名", "answer": "张三"}],
        RuntimeConfig(
            url=_DEMO_URL, scheduled_ai_review_enabled=True, scheduled_wait_manual_completion=False
        ),
    )
    assert submitted_ev.wait(timeout=3.0)
    assert len(review_calls) == 1
    assert len(started_configs) == 1
    assert started_configs[0].question_entries[1].custom_weights == [0.0, 100.0]
    assert not any(ev.get("type") == "scheduled_manual_completion_required" for ev in events)


def test_scheduled_submit_ai_review_reject_requests_manual_completion():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    reject_result = ScheduledAIReviewResult(
        approved=False,
        summary="存在明显错配",
        issues=(ScheduledAIReviewIssue(question_num=2, reason="与预期选项不符"),),
    )
    service, _, _, started_configs, _, _, manual_ev = _setup_scheduled(
        [make_parse_ok(_make_definition())],
        watch_event="scheduled_manual_completion_required",
        ai_reviewer=lambda **_kwargs: reject_result,
    )
    assert _start_default(
        service,
        opens_at,
        [{"keyword": "姓名", "answer": "张三"}, {"keyword": "第一志愿", "answer": "技术部"}],
        RuntimeConfig(
            url=_DEMO_URL, scheduled_ai_review_enabled=True, scheduled_wait_manual_completion=False
        ),
    )
    assert manual_ev.wait(timeout=3.0)
    assert started_configs == []
    pending = service.get_pending_manual_completion()
    assert pending is not None
    assert [item.question_num for item in pending["report"].pending_items] == [2]


def test_ai_timeout_or_missing_answer_requests_manual_completion():
    def timeout(**kwargs: Unpack[_ReviewCall]) -> ScheduledAIReviewResult:
        raise TimeoutError("AI 超时")

    def incomplete(**kwargs: Unpack[_ReviewCall]) -> ScheduledAIReviewResult:
        return ScheduledAIReviewResult(approved=True)

    for reviewer in (timeout, incomplete):
        service, _, _, started, _, _, manual = _setup_scheduled(
            [make_parse_ok(_make_definition())],
            watch_event="scheduled_manual_completion_required",
            ai_reviewer=reviewer,
        )
        assert _start_default(
            service,
            datetime.now(_BEIJING_TIME) - timedelta(seconds=1),
            [{"keyword": "姓名", "answer": "张三"}],
            RuntimeConfig(
                url=_DEMO_URL,
                scheduled_ai_review_enabled=True,
                scheduled_wait_manual_completion=False,
            ),
        )
        assert manual.wait(timeout=3.0)
        assert not started
        pending = service.get_pending_manual_completion()
        assert pending is not None
        assert [item.question_num for item in pending["report"].pending_items] == [2]
