from __future__ import annotations

import threading
from collections import deque
from contextlib import ExitStack
from unittest.mock import patch

import pytest
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.reverse_fill.schema import ReverseFillSpec
from surveycore.wjx.provider.http_runtime import _submitdata_answer

from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.core.engine.runtime_preparation import (
    PreparedExecutionArtifacts,
    RuntimePreparationError,
    prepare_execution_artifacts,
)
from software.core.task import ExecutionState
from software.network.session_policy import _select_user_agent_for_session
from wjx.provider import answering_builders as wjx_builders

_PREP_MOD = "software.core.engine.runtime_preparation"


class _FakeHttpResponse:
    def __init__(self, text: str) -> None:
        self.text = text

    def raise_for_status(self) -> None:
        return None


def _build_config(provider: str = "qq", url: str | None = None) -> RuntimeConfig:
    default_urls = {
        "qq": "https://wj.qq.com/s2/demo",
        "wjx": "https://www.wjx.cn/vm/demo.aspx",
        "credamo": "https://www.credamo.com/s/A73QR3ano",
    }
    return RuntimeConfig(
        url=url or default_urls[provider],
        survey_title="测试问卷",
        survey_provider=provider,
        target=5,
        threads=3,
        answer_duration=(12, 20),
        answer_datetime_window=("", ""),
        submit_interval=(1, 2),
        random_ip_enabled=True,
        random_ua_enabled=True,
        random_ua_ratios={"wechat": 20, "mobile": 30, "pc": 50},
        answer_rules=[{"num": 1, "equals": [1]}],
        question_entries=[
            QuestionEntry(
                question_type="single",
                probabilities=[100.0, 0.0],
                option_count=2,
                question_num=1,
                survey_provider=provider,
                provider_question_id="q1",
                provider_page_id="p1",
            )
        ],
        questions_info=[
            {
                "num": 1,
                "title": "Q1",
                "provider": provider,
                "provider_question_id": "q1",
                "provider_page_id": "p1",
                "options": 2,
            }
        ],
    )


def _noop_prep_patches(reverse_fill=None, configure_side_effect=None):
    stack = ExitStack()
    stack.enter_context(
        patch(f"{_PREP_MOD}.build_enabled_reverse_fill_spec", return_value=reverse_fill)
    )
    if configure_side_effect is not None:
        stack.enter_context(
            patch(f"{_PREP_MOD}.configure_probabilities", side_effect=configure_side_effect)
        )
    else:
        stack.enter_context(patch(f"{_PREP_MOD}.configure_probabilities", return_value=None))
    return stack


def test_prepare_execution_artifacts_rejects_empty_and_cancelled() -> None:
    with pytest.raises(RuntimePreparationError) as cm:
        prepare_execution_artifacts(RuntimeConfig())
    assert "未配置任何题目" in cm.value.user_message
    stop_signal = threading.Event()
    stop_signal.set()
    with pytest.raises(RuntimePreparationError, match="运行准备已取消"):
        prepare_execution_artifacts(_build_config(), stop_signal=stop_signal)


@pytest.mark.asyncio
async def test_prepare_execution_artifacts_maps_multilevel_dropdown_runtime(monkeypatch) -> None:
    vals = ["甲‐乙", "甲‐丙", "丁‐戊"]
    config = RuntimeConfig(
        url="https://www.wjx.cn/vm/demo.aspx",
        survey_provider="wjx",
        question_entries=[
            QuestionEntry(
                question_type="multilevel_dropdown",
                probabilities=[1.0, 2.0, 3.0],
                option_count=3,
                question_num=1,
                question_title="地区",
            )
        ],
        questions_info=[
            {
                "num": 1,
                "title": "地区",
                "type_code": "7",
                "provider_type": "multilevel_dropdown",
                "provider_page_raw": {"submit_values": vals},
                "option_texts": vals,
                "options": 3,
            }
        ],
    )
    with patch(f"{_PREP_MOD}._check_wjx_survey_page", return_value=False):
        prepared = prepare_execution_artifacts(config)
    rc = prepared.execution_config_template
    assert prepared.question_entries[0].question_type == "multilevel_dropdown"
    assert rc.question_config_index_map[1] == ("dropdown", 0)
    assert rc.droplist_prob == [[1 / 6, 1 / 3, 1 / 2]]
    assert rc.questions_metadata[1].provider_page_raw["submit_values"] == vals
    rc.questions_metadata[1].provider_type = "multilevel_dropdown"
    rc.questions_metadata[1].forced_option_index = 0

    async def resolve_texts(*_args):
        return vals

    monkeypatch.setattr(wjx_builders, "_resolve_runtime_option_texts", resolve_texts)
    monkeypatch.setattr(wjx_builders, "weighted_index", lambda _p: 0)
    action = await wjx_builders.build_answer_action(
        None, rc.questions_metadata[1], ExecutionState(config=rc), psycho_plan=None
    )
    assert action is not None and action.kind == "text" and action.text_values == ("甲‐乙",)
    assert _submitdata_answer(action) == "甲‐乙"


def test_prepare_execution_artifacts_rejects_zero_multilevel_weights() -> None:
    config = RuntimeConfig(
        url="https://www.wjx.cn/vm/demo.aspx",
        survey_provider="wjx",
        question_entries=[
            QuestionEntry(
                question_type="multilevel_dropdown",
                probabilities=[0.0, 0.0],
                option_count=2,
                question_num=1,
                question_title="地区",
            )
        ],
        questions_info=[{"num": 1, "title": "地区", "type_code": "7", "options": 2}],
    )
    with (
        patch(f"{_PREP_MOD}._check_wjx_survey_page", return_value=False),
        pytest.raises(RuntimePreparationError, match="配置存在冲突"),
    ):
        prepare_execution_artifacts(config)


@pytest.mark.parametrize(
    ("html", "expected_msg", "exact"),
    [
        ("<script>var isRunning = 0;</script>", "问卷已停止，无法作答", True),
        (
            '<script>var nowTime = "2026-12-08 09:00:00";</script><div id="divstarttime" left="90"></div>',
            "2026-12-08 09:01:30（北京时间）",
            False,
        ),
    ],
)
def test_prepare_execution_artifacts_blocks_unavailable_wjx_before_runtime(
    html, expected_msg, exact
) -> None:
    config = _build_config("wjx", "https://v.wjx.cn/vm/demo.aspx")
    with (
        patch("software.network.http.get", return_value=_FakeHttpResponse(html)) as http_get,
        patch(f"{_PREP_MOD}.validate_question_config", return_value=""),
        pytest.raises(RuntimePreparationError) as cm,
    ):
        prepare_execution_artifacts(config)
    if exact:
        assert cm.value.user_message == expected_msg
        assert http_get.call_args.kwargs.get("proxies") == {}
    else:
        assert expected_msg in cm.value.user_message


@pytest.mark.parametrize(
    ("remote_flag", "saved_flag", "weixin_ua_enabled", "requires_wechat", "custom_ratios"),
    [
        (0, True, True, False, None),
        (1, None, True, True, None),
        (None, True, True, True, None),
        (None, None, True, False, None),
        (1, True, False, True, None),
        (1, True, True, True, {"wechat": 0, "mobile": 100, "pc": 0}),
    ],
)
def test_prepare_execution_artifacts_uses_wechat_for_weixin_only_wjx(
    remote_flag, saved_flag, weixin_ua_enabled, requires_wechat, custom_ratios
) -> None:
    config = _build_config("wjx")
    config.random_ua_enabled = False
    config.allow_weixin = saved_flag
    config.weixin_random_ua_enabled = weixin_ua_enabled
    payload = serialize_runtime_config(config)
    if custom_ratios is None:
        payload.pop("weixin_random_ua_ratios")
    else:
        payload["weixin_random_ua_ratios"] = custom_ratios
    config = deserialize_runtime_config(
        serialize_runtime_config(deserialize_runtime_config(payload))
    )
    assert (
        config.allow_weixin is saved_flag and config.weixin_random_ua_enabled is weixin_ua_enabled
    )
    flag_script = f"var allowWeiXin = {remote_flag};" if remote_flag is not None else ""
    html = f"<script>\nvar isRunning = 1;\n{flag_script}\n</script><p>此问卷处于停止状态，无法作答是题目内容。</p>"
    with patch("software.network.http.get", return_value=_FakeHttpResponse(html)):
        execution = prepare_execution_artifacts(config).execution_config_template
    profile = _select_user_agent_for_session(ExecutionState(config=execution))
    assert not config.random_ua_enabled and config.random_ua_ratios == {
        "wechat": 20,
        "mobile": 30,
        "pc": 50,
    }
    expected_ratios = (
        (custom_ratios or {"wechat": 100, "mobile": 0, "pc": 0})
        if requires_wechat
        else config.random_ua_ratios
    )
    assert execution.user_agent_ratios == expected_ratios
    if requires_wechat and weixin_ua_enabled:
        assert profile is not None and profile.category == ("mobile" if custom_ratios else "wechat")
    else:
        assert profile is None


def test_prepare_execution_artifacts_builds_template_and_questions_metadata() -> None:
    config = _build_config()

    def fake_configure(entries, *, ctx, reliability_mode_enabled: bool) -> None:
        assert len(entries) == 1 and reliability_mode_enabled
        ctx.single_prob = [[100.0, 0.0]]
        ctx.question_config_index_map = {1: ("single", 0)}

    with (
        _noop_prep_patches(configure_side_effect=fake_configure),
        patch(f"{_PREP_MOD}.set_proxy_occupy_minute_by_answer_duration") as sync_proxy,
    ):
        artifacts = prepare_execution_artifacts(config, fallback_survey_title="后备标题")
    tpl = artifacts.execution_config_template
    assert isinstance(artifacts, PreparedExecutionArtifacts) and artifacts.survey_provider == "qq"
    assert (tpl.survey_title, tpl.target_num, tpl.num_threads) == ("测试问卷", 5, 3)
    assert tpl.question_config_index_map == {1: ("single", 0)}
    assert tpl.questions_metadata[1].provider == "qq" and tpl.questions_metadata[1].title == "Q1"
    assert tpl.provider_question_metadata_map == {"qq:p1:q1": tpl.questions_metadata[1]}
    assert tpl.answer_rules == [{"num": 1, "equals": [1]}] and tpl.answer_datetime_window_ms == (
        0,
        0,
    )
    assert tpl.proxy_ip_pool == deque()
    sync_proxy.assert_called_once_with((12, 20), survey_provider="qq")


@pytest.mark.parametrize(
    ("window", "expected_error"),
    [
        (("", ""), None),
        (("2026-02-10 09:00:00", "2026-02-10 10:00:00"), None),
        (("2026-02-10 09:00:00", ""), "未配完整"),
        (("2026-02-10 10:00:00", "2026-02-10 09:00:00"), "必须晚于"),
        (("2026-02-10 09:00:00", "2026-02-10 09:00:10"), "太窄"),
    ],
)
def test_prepare_execution_artifacts_validates_credamo_datetime_window(
    window, expected_error
) -> None:
    config = _build_config("credamo")
    config.answer_datetime_window = window
    if expected_error is not None:
        with pytest.raises(RuntimePreparationError, match=expected_error):
            prepare_execution_artifacts(config)
        return
    with _noop_prep_patches():
        start_ms, end_ms = prepare_execution_artifacts(
            config
        ).execution_config_template.answer_datetime_window_ms
    assert (start_ms, end_ms) == (0, 0) if window == ("", "") else (end_ms > start_ms > 0)


def test_prepare_execution_artifacts_fallback_title_and_thread_clamping() -> None:
    config = _build_config()
    config.survey_title, config.threads = "", 99
    with _noop_prep_patches():
        artifacts = prepare_execution_artifacts(config, fallback_survey_title="解析得到的标题")
    assert artifacts.execution_config_template.survey_title == "解析得到的标题"
    assert artifacts.execution_config_template.num_threads == 64
    assert (
        artifacts.questions_info[0].provider == "qq"
        and artifacts.questions_info[0] is not config.questions_info[0]
    )


def test_prepare_execution_artifacts_uses_reverse_fill_sample_count_and_threads() -> None:
    config = _build_config()
    config.target, config.threads, config.reverse_fill_threads = 2, 8, 3
    spec = ReverseFillSpec(
        source_path="D:/demo.xlsx",
        selected_format="wjx_sequence",
        detected_format="wjx_sequence",
        start_row=1,
        total_samples=9,
        available_samples=9,
        target_num=9,
    )
    with _noop_prep_patches(reverse_fill=spec):
        tpl = prepare_execution_artifacts(config).execution_config_template
    assert (tpl.target_num, tpl.num_threads) == (9, 3)
