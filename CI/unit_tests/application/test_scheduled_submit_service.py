from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from typing import Any, cast

from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta
from surveycore.providers.errors import SurveyNotOpenError, SurveyStoppedError

import software.application.scheduled_submit_service as scheduled_submit_module
from software.application.run_state_store import RunStateStore
from software.application.scheduled_submit_service import ScheduledSubmitService
from software.application.survey_parse_service import SurveyParseService
from software.core.config.schema import RuntimeConfig
from software.providers.contracts import (
    ProviderErrorCategory,
    ProviderFailure,
    ProviderParseResult,
)

_BEIJING_TIME = timezone(timedelta(hours=8))


class _SequenceParseEngine:
    def __init__(self, outcomes: list[ProviderParseResult]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[str] = []

    def parse_survey(self, url: str) -> Future[ProviderParseResult]:
        self.calls.append(url)
        future: Future[ProviderParseResult] = Future()
        outcome = self._outcomes.pop(0) if self._outcomes else self._last_outcome
        self._last_outcome = outcome
        future.set_result(outcome)
        return future


def _make_definition() -> SurveyDefinition:
    return SurveyDefinition(
        provider="wjx",
        title="定时抢志愿测试",
        questions=(
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=2,
                title="第一志愿",
                type_code="3",
                options=2,
                option_texts=["宣传部", "技术部"],
            ),
        ),
        allow_weixin=True,
    )


def test_parse_service_distinguishes_not_open_from_stopped():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=10)
    not_open_exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=opens_at)
    not_open_exc.server_time_offset_seconds = 1.25
    not_open_exc.survey_title = "抢志愿报名表"

    stopped_exc = SurveyStoppedError("问卷已停止，无法作答")

    engine = _SequenceParseEngine(
        [
            ProviderParseResult(
                provider="wjx",
                failure=ProviderFailure(
                    provider="wjx",
                    exception=not_open_exc,
                    category=ProviderErrorCategory.UNAVAILABLE,
                    message=str(not_open_exc),
                ),
            ),
            ProviderParseResult(
                provider="wjx",
                failure=ProviderFailure(
                    provider="wjx",
                    exception=stopped_exc,
                    category=ProviderErrorCategory.UNAVAILABLE,
                    message=str(stopped_exc),
                ),
            ),
        ]
    )
    store = RunStateStore()
    service = SurveyParseService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        emit_event=lambda _ev: None,
        dispatch_async=lambda cb: cb(),
    )

    service.parse_survey("https://v.wjx.cn/vm/demo1.aspx")
    scheduled_snap = store.get_survey_snapshot()
    assert scheduled_snap["phase"] == "scheduled"
    assert scheduled_snap["error_code"] == "survey_not_open"
    assert scheduled_snap["scheduled_opens_at"] == opens_at.isoformat()
    assert scheduled_snap["scheduled_server_offset_seconds"] == 1.25
    assert scheduled_snap["survey_title"] == "抢志愿报名表"
    assert scheduled_snap["allow_weixin"] is True

    service.parse_survey("https://v.wjx.cn/vm/demo2.aspx")
    stopped_snap = store.get_survey_snapshot()
    assert stopped_snap["phase"] == "error"
    assert stopped_snap["error_code"] == "survey_unavailable"


def test_scheduled_submit_probes_until_open_and_triggers_single_wechat_submit():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(milliseconds=100)
    not_open_exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=opens_at)
    definition = _make_definition()
    engine = _SequenceParseEngine(
        [
            ProviderParseResult(
                provider="wjx",
                failure=ProviderFailure(
                    provider="wjx",
                    exception=not_open_exc,
                    category=ProviderErrorCategory.UNAVAILABLE,
                    message=str(not_open_exc),
                ),
            ),
            ProviderParseResult(
                provider="wjx",
                definition=definition,
            ),
        ]
    )
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    done_event = threading.Event()

    def _on_start_run(cfg: RuntimeConfig) -> None:
        started_configs.append(cfg)
        done_event.set()

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=_on_start_run,
        emit_event=lambda _ev: None,
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
    )

    started = service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[
            {"keyword": "姓名", "answer": "王五"},
            {"keyword": "志愿", "answer": "技术部"},
        ],
        base_config=RuntimeConfig(url="https://v.wjx.cn/vm/demo1.aspx", target=10, threads=4),
    )
    assert started is True
    assert done_event.wait(timeout=3.0)
    assert len(started_configs) == 1

    cfg = started_configs[0]
    assert cfg.target == 1
    assert cfg.threads == 1
    assert cfg.random_ua_ratios == {"wechat": 100, "mobile": 0, "pc": 0}
    assert cfg.allow_weixin is True
    assert cfg.question_entries[0].texts == ["王五"]
    assert cfg.question_entries[1].custom_weights == [0.0, 100.0]
    assert service.active is False


def test_scheduled_submit_cancel_stops_waiting_cleanly():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=30)
    engine = _SequenceParseEngine([])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=started_configs.append,
        emit_event=lambda _ev: None,
        dispatch_async=lambda cb: cb(),
        wait_tick_seconds=0.05,
    )

    assert (
        service.start(
            url="https://v.wjx.cn/vm/demo1.aspx",
            opens_at=opens_at,
            server_offset_seconds=0.0,
            rules=[{"keyword": "姓名", "answer": "张三"}],
            base_config=RuntimeConfig(url="https://v.wjx.cn/vm/demo1.aspx"),
        )
        is True
    )
    assert service.active is True
    waiting_snap = cast(dict[str, Any], store.get_runtime_snapshot())
    waiting_text = str(waiting_snap["scheduled"]["status_text"])
    assert waiting_text.startswith("距离开放 ")
    assert "微信" not in waiting_text
    assert "预计" not in waiting_text
    assert service.cancel(emit_stopped=True) is True
    assert service.active is False
    time.sleep(0.08)
    assert started_configs == []
    snap = cast(dict[str, Any], store.get_runtime_snapshot())
    assert snap["running"] is False
    assert snap["terminal_stop"]["category"] == "user_stopped"


def test_parse_service_non_wjx_not_open_does_not_enter_wjx_scheduled_flow():
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=10)
    not_open_exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=opens_at)
    engine = _SequenceParseEngine(
        [
            ProviderParseResult(
                provider="qq",
                failure=ProviderFailure(
                    provider="qq",
                    exception=not_open_exc,
                    category=ProviderErrorCategory.UNAVAILABLE,
                    message=str(not_open_exc),
                ),
            )
        ]
    )
    store = RunStateStore()
    service = SurveyParseService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        emit_event=lambda _ev: None,
        dispatch_async=lambda cb: cb(),
    )

    service.parse_survey("https://wj.qq.com/s2/123456/abcd/")
    snap = store.get_survey_snapshot()
    assert snap["phase"] == "error"
    assert snap["error_code"] == "survey_unavailable"
    assert snap["survey_provider"] == "qq"
    assert snap["allow_weixin"] is None


def test_scheduled_submit_cancel_before_queued_handoff_prevents_start():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition()
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    queued_callbacks: list[Any] = []
    handoff_queued = threading.Event()

    def _queue_callback(cb: Any) -> None:
        queued_callbacks.append(cb)
        if getattr(cb, "__name__", "") == "_handoff_to_run_service":
            handoff_queued.set()

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=started_configs.append,
        emit_event=lambda _ev: None,
        dispatch_async=_queue_callback,
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[{"keyword": "姓名", "answer": "王五"}, {"keyword": "志愿", "answer": "技术部"}],
        base_config=RuntimeConfig(url="https://v.wjx.cn/vm/demo1.aspx"),
    )
    assert handoff_queued.wait(timeout=3.0)
    assert service.active is True
    assert service.cancel(emit_stopped=True) is True
    assert service.active is False

    for cb in queued_callbacks:
        cb()

    assert started_configs == []
    snap = cast(dict[str, Any], store.get_runtime_snapshot())
    assert snap["running"] is False
    assert snap["terminal_stop"]["category"] == "user_stopped"


def test_scheduled_submit_aborts_when_prefill_rule_cannot_uniquely_match():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = SurveyDefinition(
        provider="wjx",
        title="隐私条款测试",
        questions=(
            SurveyQuestionMeta(
                num=1,
                title="隐私保护条款",
                type_code="3",
                options=2,
                option_texts=["我同意", "我不同意"],
            ),
        ),
        allow_weixin=True,
    )
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    events: list[dict[str, Any]] = []
    failed_event = threading.Event()

    def _emit_event(ev: Any) -> None:
        payload = ev.to_dict() if hasattr(ev, "to_dict") else dict(ev)
        events.append(payload)
        if payload.get("type") == "run_failed":
            failed_event.set()

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=started_configs.append,
        emit_event=_emit_event,
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[{"keyword": "隐私", "answer": "不同意提交"}],
        base_config=RuntimeConfig(
            url="https://v.wjx.cn/vm/demo1.aspx",
            scheduled_wait_manual_completion=False,
        ),
    )
    assert failed_event.wait(timeout=3.0)
    assert started_configs == []
    assert any(
        ev.get("type") == "run_failed" and "第1题" in str(ev.get("detail", "")) for ev in events
    )


def test_scheduled_submit_returns_to_waiting_when_open_time_postponed(monkeypatch):
    initial_opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    postponed_opens_at = datetime.now(_BEIJING_TIME) + timedelta(hours=1)
    not_open_exc = SurveyNotOpenError("该问卷暂未开放，无法解析", opens_at=postponed_opens_at)
    engine = _SequenceParseEngine(
        [
            ProviderParseResult(
                provider="wjx",
                failure=ProviderFailure(
                    provider="wjx",
                    exception=not_open_exc,
                    category=ProviderErrorCategory.UNAVAILABLE,
                    message=str(not_open_exc),
                ),
            )
        ]
    )
    store = RunStateStore()
    clock = {"now": 1000.0}
    monkeypatch.setattr(scheduled_submit_module.time, "monotonic", lambda: clock["now"])

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=lambda _cfg: None,
        emit_event=lambda _ev: None,
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.5,
        probe_interval_seconds=0.05,
        probe_timeout_after_open_seconds=120.0,
        wait_tick_seconds=0.05,
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=initial_opens_at,
        server_offset_seconds=0.0,
        rules=[],
        base_config=RuntimeConfig(url="https://v.wjx.cn/vm/demo1.aspx"),
    )
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        snap = cast(dict[str, Any], store.get_runtime_snapshot())
        if len(engine.calls) >= 1 and snap["scheduled"]["stage"] == "waiting":
            break
        time.sleep(0.02)

    clock["now"] = 1130.0
    time.sleep(0.12)
    snap = cast(dict[str, Any], store.get_runtime_snapshot())
    assert len(engine.calls) == 1
    assert snap["scheduled"]["stage"] == "waiting"
    assert snap["scheduled"]["opens_at"] == postponed_opens_at.isoformat()
    assert service.cancel(emit_stopped=True) is True


def test_scheduled_submit_logs_do_not_expose_prefill_answer_values(caplog):
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition()
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    done_event = threading.Event()

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=lambda _cfg: done_event.set(),
        emit_event=lambda _ev: None,
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
    )

    with caplog.at_level(logging.INFO):
        assert service.start(
            url="https://v.wjx.cn/vm/demo1.aspx",
            opens_at=opens_at,
            server_offset_seconds=0.0,
            rules=[
                {"keyword": "姓名", "answer": "测试敏感姓名999"},
                {"keyword": "志愿", "answer": "技术部"},
            ],
            base_config=RuntimeConfig(url="https://v.wjx.cn/vm/demo1.aspx"),
        )
        assert done_event.wait(timeout=3.0)

    joined_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "第1题" in joined_logs
    assert "已命中预填规则" in joined_logs
    assert "测试敏感姓名999" not in joined_logs


def test_scheduled_submit_pauses_for_manual_completion_and_submits_after_fill():
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = SurveyDefinition(
        provider="wjx",
        title="含未匹配题的定时问卷",
        questions=(
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(num=2, title="临时口令", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=3,
                title="意向部门",
                type_code="3",
                options=2,
                option_texts=["宣传部", "技术部"],
            ),
        ),
        allow_weixin=True,
    )
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    manual_event = threading.Event()
    submitted_event = threading.Event()
    events: list[dict[str, Any]] = []

    def _emit_event(ev: Any) -> None:
        payload = ev.to_dict() if hasattr(ev, "to_dict") else dict(ev)
        events.append(payload)
        if payload.get("type") == "scheduled_manual_completion_required":
            manual_event.set()

    def _on_start(cfg: RuntimeConfig) -> None:
        started_configs.append(cfg)
        submitted_event.set()

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=_on_start,
        emit_event=_emit_event,
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[
            {"keyword": "姓名", "answer": "张三"},
            {"keyword": "意向部门", "answer": "部"},
        ],
        base_config=RuntimeConfig(
            url="https://v.wjx.cn/vm/demo1.aspx",
            answer_duration=(6, 12),
            scheduled_wait_manual_completion=True,
        ),
    )
    assert manual_event.wait(timeout=3.0)
    assert started_configs == []
    assert service.active is True

    snap = cast(dict[str, Any], store.get_runtime_snapshot())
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
    entries[1].texts = ["SECRET-2026"]
    entries[1].text_random_mode = "none"
    entries[2].custom_weights = [0.0, 100.0]
    entries[2].probabilities = [0.0, 100.0]
    entries[2].distribution_mode = "custom"

    assert service.submit_manual_completion(entries, skip_answer_duration=True) is True
    assert submitted_event.wait(timeout=3.0)
    assert len(started_configs) == 1
    cfg = started_configs[0]
    assert cfg.answer_duration == (0, 0)
    assert cfg.question_entries[0].texts == ["张三"]
    assert cfg.question_entries[1].texts == ["SECRET-2026"]
    assert cfg.question_entries[2].custom_weights == [0.0, 100.0]
    assert service.active is False
    assert service.get_pending_manual_completion() is None


def test_scheduled_submit_manual_completion_deducts_elapsed_answer_duration(monkeypatch):
    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = SurveyDefinition(
        provider="wjx",
        title="扣减耗时测试",
        questions=(
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(num=2, title="临时口令", type_code="1", is_text_like=True),
        ),
        allow_weixin=True,
    )
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    manual_event = threading.Event()
    clock = {"now": 500.0}
    monkeypatch.setattr(scheduled_submit_module.time, "monotonic", lambda: clock["now"])

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=started_configs.append,
        emit_event=lambda ev: (
            manual_event.set()
            if (ev.to_dict() if hasattr(ev, "to_dict") else dict(ev)).get("type")
            == "scheduled_manual_completion_required"
            else None
        ),
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[{"keyword": "姓名", "answer": "张三"}],
        base_config=RuntimeConfig(
            url="https://v.wjx.cn/vm/demo1.aspx",
            answer_duration=(10, 20),
            scheduled_wait_manual_completion=True,
        ),
    )
    assert manual_event.wait(timeout=3.0)
    pending = service.get_pending_manual_completion()
    assert pending is not None
    entries = pending["entries"]
    entries[1].texts = ["OK"]

    clock["now"] = 506.0
    assert service.submit_manual_completion(entries, skip_answer_duration=False) is True
    assert len(started_configs) == 1
    assert started_configs[0].answer_duration == (4, 14)


def test_scheduled_submit_ai_review_fills_unmatched_and_submits_without_manual_prompt():
    from software.core.scheduled_ai_review import (
        ScheduledAIReviewAnswer,
        ScheduledAIReviewResult,
    )

    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition()
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    events: list[dict[str, Any]] = []
    submitted_event = threading.Event()
    review_calls: list[dict[str, Any]] = []

    def fake_reviewer(**kwargs: Any) -> ScheduledAIReviewResult:
        review_calls.append(kwargs)
        return ScheduledAIReviewResult(
            approved=True,
            summary="AI 已补全第2题并复核通过",
            answers=(ScheduledAIReviewAnswer(question_num=2, answer="技术部"),),
        )

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=lambda cfg: (started_configs.append(cfg), submitted_event.set()),
        emit_event=lambda ev: events.append(ev.to_dict() if hasattr(ev, "to_dict") else dict(ev)),
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
        ai_reviewer=fake_reviewer,
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[{"keyword": "姓名", "answer": "张三"}],
        base_config=RuntimeConfig(
            url="https://v.wjx.cn/vm/demo1.aspx",
            scheduled_ai_review_enabled=True,
            scheduled_wait_manual_completion=False,
        ),
    )
    assert submitted_event.wait(timeout=3.0)
    assert len(review_calls) == 1
    assert len(started_configs) == 1
    assert started_configs[0].question_entries[1].custom_weights == [0.0, 100.0]
    assert not any(ev.get("type") == "scheduled_manual_completion_required" for ev in events)


def test_scheduled_submit_ai_review_reject_fails_without_opening_manual_dialog():
    from software.core.scheduled_ai_review import (
        ScheduledAIReviewIssue,
        ScheduledAIReviewResult,
    )

    opens_at = datetime.now(_BEIJING_TIME) - timedelta(seconds=1)
    definition = _make_definition()
    engine = _SequenceParseEngine([ProviderParseResult(provider="wjx", definition=definition)])
    store = RunStateStore()
    started_configs: list[RuntimeConfig] = []
    events: list[dict[str, Any]] = []
    failed_event = threading.Event()

    def _on_event(ev: Any) -> None:
        payload = ev.to_dict() if hasattr(ev, "to_dict") else dict(ev)
        events.append(payload)
        if payload.get("type") == "run_failed":
            failed_event.set()

    service = ScheduledSubmitService(
        async_engine_client=cast(Any, engine),
        state_store=store,
        start_run_callback=started_configs.append,
        emit_event=_on_event,
        dispatch_async=lambda cb: cb(),
        lead_probe_seconds=1.0,
        probe_interval_seconds=0.05,
        wait_tick_seconds=0.05,
        ai_reviewer=lambda **_kwargs: ScheduledAIReviewResult(
            approved=False,
            summary="存在明显错配",
            issues=(ScheduledAIReviewIssue(question_num=2, reason="与预期选项不符"),),
        ),
    )

    assert service.start(
        url="https://v.wjx.cn/vm/demo1.aspx",
        opens_at=opens_at,
        server_offset_seconds=0.0,
        rules=[
            {"keyword": "姓名", "answer": "张三"},
            {"keyword": "第一志愿", "answer": "技术部"},
        ],
        base_config=RuntimeConfig(
            url="https://v.wjx.cn/vm/demo1.aspx",
            scheduled_ai_review_enabled=True,
            scheduled_wait_manual_completion=True,
        ),
    )
    assert failed_event.wait(timeout=3.0)
    assert started_configs == []
    assert not any(ev.get("type") == "scheduled_manual_completion_required" for ev in events)
    assert any("AI 复核未通过" in str(ev.get("detail") or "") for ev in events)
