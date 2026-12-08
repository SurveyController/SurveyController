from __future__ import annotations

from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, cast

from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta
from surveycore.providers.errors import SurveyNotOpenError, SurveyStoppedError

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
    setattr(not_open_exc, "server_time_offset_seconds", 1.25)
    setattr(not_open_exc, "survey_title", "抢志愿报名表")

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
