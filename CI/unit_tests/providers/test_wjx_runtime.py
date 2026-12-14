from __future__ import annotations

import pytest
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.providers.http_runtime_fakes import setup_wjx_runtime_harness
from software.core.config.codec import UserAgentProfile
from software.core.task import ExecutionConfig, ExecutionState
from wjx.provider import http_runtime as wjx_http

_STARTTIME_HTML = "<html><body><input type='hidden' value='2026/5/30 1:23:18' id='starttime' name='starttime' /></body></html>"


@pytest.mark.asyncio
async def test_wjx_http_runtime_uses_proxy_and_posts_submitdata(monkeypatch) -> None:
    config, state, captured, load_kwargs = setup_wjx_runtime_harness(
        monkeypatch, page_html=_STARTTIME_HTML
    )
    monkeypatch.setattr(wjx_http.time, "time", lambda: 1710000000.0)
    monkeypatch.setattr(wjx_http.random, "gauss", lambda center, _std: center)
    assert (
        await wjx_http.brush_wjx_http(
            config, state, proxy_address="http://1.1.1.1:80", user_agent="UA"
        )
        is True
    )
    assert load_kwargs["proxies"] == {} and captured["proxies"] == "http://1.1.1.1:80"
    assert captured["data"] == {"submitdata": "1$1", "sceneId": "q0hcfsca"}
    params = captured["params"]
    assert isinstance(params, dict)
    assert params["starttime"] == wjx_http._format_wjx_starttime(1710000000 - 90)


@pytest.mark.asyncio
async def test_wjx_http_runtime_uses_wechat_channel_params_for_wechat_profile(monkeypatch) -> None:
    config, state, captured, _ = setup_wjx_runtime_harness(monkeypatch, page_html=_STARTTIME_HTML)
    ua = "Mozilla/5.0 MicroMessenger/8.0.43 WeChat/arm64"
    assert (
        await wjx_http.brush_wjx_http(
            config,
            state,
            user_agent=ua,
            user_agent_profile=UserAgentProfile("wechat", "wechat", ua, "微信"),
        )
        is True
    )
    params = captured["params"]
    assert isinstance(params, dict)
    assert (params["source"], params["iwx"], params["wxfs"], params["wxappid"]) == (
        "微信",
        "1",
        "100",
        "wx8fe84c5d52db247a",
    )
    assert "openid" in params and "unionId" in params


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ua", "category", "expected_source", "check_default_pc_ua"),
    [
        (None, None, "直链访问", True),
        ("Mozilla/5.0 Chrome/121.0.0.0 Mobile Safari/537.36", "mobile", "手机访问", False),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/121.0.0.0 Safari/537.36",
            "pc",
            "直链访问",
            False,
        ),
    ],
)
async def test_wjx_http_runtime_channel_profiles(
    monkeypatch, ua, category, expected_source, check_default_pc_ua
) -> None:
    config, state, captured, _ = setup_wjx_runtime_harness(monkeypatch)
    profile = UserAgentProfile(category, category, ua, category) if category is not None else None
    assert (
        await wjx_http.brush_wjx_http(config, state, user_agent=ua, user_agent_profile=profile)
        is True
    )
    params = captured["params"]
    assert isinstance(params, dict)
    assert params["source"] == expected_source
    assert "iwx" not in params and "wxfs" not in params
    if check_default_pc_ua:
        headers = captured["headers"]
        assert isinstance(headers, dict)
        header_ua = str(headers["User-Agent"])
        assert "MicroMessenger" not in header_ua and "Windows NT" in header_ua


@pytest.mark.asyncio
async def test_wjx_http_runtime_passes_slot_label_to_reverse_fill_builder(monkeypatch) -> None:
    config = ExecutionConfig(
        url="https://www.wjx.cn/vm/demo.aspx",
        survey_provider="wjx",
        questions_metadata={
            1: SurveyQuestionMeta(
                num=1, title="Q1", type_code="3", option_texts=["A", "B"], options=2
            )
        },
    )
    seen: list[str] = []

    async def fake_build(_driver, q, _ctx, **kwargs):
        seen.append(str(kwargs.get("thread_name") or ""))
        return AnswerAction(
            question_num=int(q.num), kind="choice", selected_indices=(0,), record_type="single"
        )

    monkeypatch.setattr(wjx_http, "build_answer_action", fake_build)
    plan = await wjx_http._build_action_plan(
        config,
        ExecutionState(config=config),
        psycho_plan=None,
        stop_signal=None,
        thread_name="Slot-2",
    )
    assert [a.question_num for a in plan.actions] == [1] and seen == ["Slot-2"]


@pytest.mark.asyncio
async def test_wjx_http_runtime_clears_prefill_cache_on_error(monkeypatch) -> None:
    config, state, _, _ = setup_wjx_runtime_harness(
        monkeypatch,
        page_html=_STARTTIME_HTML,
        questions_metadata={1: SurveyQuestionMeta(num=1, title="Q1", type_code="1", text_inputs=1)},
    )
    config.question_config_index_map = {1: ("text", 0)}
    config.text_ai_flags = [True]

    async def fake_prefill(_qs, ctx, *, thread_name=""):
        ctx.set_ai_prefill_answers(thread_name, {1: ("缓存答案",)})

    async def boom(*_a, **_kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(wjx_http, "prefill_ai_answers_for_questions", fake_prefill)
    monkeypatch.setattr(wjx_http, "build_answer_action", boom)
    with pytest.raises(RuntimeError, match="boom"):
        await wjx_http.brush_wjx_http(config, state, thread_name="slot-3")
    assert state.get_ai_prefill_answer("slot-3", 1) is None
