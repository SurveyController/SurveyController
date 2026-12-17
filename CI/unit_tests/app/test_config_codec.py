from __future__ import annotations

import random
from collections import Counter
from dataclasses import fields

import pytest
from surveycore.core.questions.schema import QuestionEntry
from surveycore.core.reverse_fill.schema import REVERSE_FILL_FORMAT_WJX_SEQUENCE
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import assert_attrs
from software.app.config import DEFAULT_USER_AGENT, USER_AGENT_PRESETS
from software.core.config.codec import (
    UserAgentProfile,
    _select_user_agent_from_ratios,
    build_runtime_config_snapshot,
    deserialize_question_entry,
    deserialize_runtime_config,
    normalize_runtime_config_payload,
    serialize_question_entry,
    serialize_runtime_config,
    set_question_id,
)
from software.core.config.schema import RuntimeConfig


def test_target_alpha_defaults_and_bounds() -> None:
    assert RuntimeConfig().psycho_target_alpha == 0.75
    assert normalize_runtime_config_payload({}).psycho_target_alpha == 0.75
    for value, expected in [("invalid", 0.75), (0.50, 0.60), (0.85, 0.85), (0.99, 0.95)]:
        cfg = normalize_runtime_config_payload({"psycho_target_alpha": value})
        assert cfg.psycho_target_alpha == expected


def _ua(w: int, m: int, p: int) -> dict[str, int]:
    return {"wechat": w, "mobile": m, "pc": p}


def test_default_user_agent_and_roundtrip_fields() -> None:
    assert USER_AGENT_PRESETS["pc_web"]["ua"] == DEFAULT_USER_AGENT
    assert "Windows NT" in DEFAULT_USER_AGENT
    window = ("2026-02-10 09:00:00", "2026-02-10 10:00:00")
    original = RuntimeConfig(
        reverse_fill_enabled=True,
        reverse_fill_source_path="D:/demo.xlsx",
        reverse_fill_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        reverse_fill_start_row=3,
        reverse_fill_threads=4,
        answer_datetime_window=window,
        ai_config_mode="override",
        ai_model="model-a",
    )
    payload = serialize_runtime_config(original)
    assert payload["answer_datetime_window"] == window
    restored = deserialize_runtime_config(payload)
    for name in (
        "reverse_fill_enabled",
        "reverse_fill_source_path",
        "reverse_fill_format",
        "reverse_fill_start_row",
        "reverse_fill_threads",
        "answer_datetime_window",
        "ai_config_mode",
        "ai_model",
    ):
        assert getattr(restored, name) == getattr(original, name)


def test_runtime_config_roundtrip_keeps_questions_info_provider_metadata() -> None:
    media = dict(
        kind="image",
        scope="title",
        index=None,
        source_url="https://example.com/q3.png",
        label="题干图",
    )
    question = SurveyQuestionMeta(
        num=3,
        title="联系方式",
        type_code="1",
        option_texts=["姓名", "电话"],
        question_media=[media],
        provider="qq",
        provider_question_id="question-3",
        provider_page_id="page-2",
        provider_type="text",
        required=True,
        logic_parse_status="unknown",
    )
    cfg = RuntimeConfig(
        survey_provider="qq",
        questions_info=[question],
    )
    payload = serialize_runtime_config(cfg)
    restored = deserialize_runtime_config(payload)
    questions = payload["questions_info"]
    assert isinstance(questions, list)
    p_info = questions[0]
    meta_fields = {
        key: getattr(question, key)
        for key in (
            "provider",
            "provider_question_id",
            "provider_page_id",
            "provider_type",
            "required",
            "logic_parse_status",
        )
    }
    for k, v in meta_fields.items():
        if k != "provider":
            assert p_info[k] == v
    assert p_info["question_media"][0]["source_url"] == "https://example.com/q3.png"
    assert restored.questions_info is not None and len(restored.questions_info) == 1
    info = restored.questions_info[0]
    set_question_id(info, "local-question-id")
    reloaded = deserialize_runtime_config(serialize_runtime_config(restored))
    assert reloaded.questions_info
    assert_attrs(reloaded.questions_info[0], {"question_id": "local-question-id"})
    assert_attrs(info, meta_fields)
    assert info.question_media[0]["label"] == "题干图"


def test_build_runtime_config_snapshot_returns_detached_copies() -> None:
    cfg = RuntimeConfig(
        survey_provider="wjx",
        answer_rules=[{"question_num": 1, "equals": [0]}],
        dimension_groups=["情绪维度"],
        question_entries=[
            QuestionEntry("single", [60.0, 40.0], texts=["A", "B"], option_count=2, question_num=1)
        ],
        questions_info=[
            SurveyQuestionMeta(
                num=1,
                title="单选题",
                type_code="3",
                option_texts=["A", "B"],
                provider_question_id="q1",
            )
        ],
    )
    snap = build_runtime_config_snapshot(cfg)
    assert snap is not cfg and snap.question_entries is not cfg.question_entries
    assert snap.questions_info and cfg.questions_info
    assert snap.question_entries[0].texts and cfg.question_entries[0].texts
    assert snap.questions_info is not cfg.questions_info
    assert snap.question_entries[0] is not cfg.question_entries[0]
    assert snap.questions_info[0] is not cfg.questions_info[0]
    snap.question_entries[0].texts[0] = snap.questions_info[0].option_texts[0] = "已修改"
    assert isinstance(snap.answer_rules[0]["equals"], list)
    assert isinstance(cfg.answer_rules[0]["equals"], list)
    snap.answer_rules[0]["equals"][0] = 9
    snap.dimension_groups[0] = "新维度"
    assert cfg.question_entries[0].texts[0] == "A" and cfg.questions_info[0].option_texts[0] == "A"
    assert cfg.answer_rules[0]["equals"][0] == 0 and cfg.dimension_groups[0] == "情绪维度"


def test_unknown_fields_schema_version_and_secret_export() -> None:
    cfg = normalize_runtime_config_payload(
        dict(
            url="https://example.test",
            unknown_field=1,
            question_entries=[{"question_type": "single", "unexpected": 1}],
            questions_info=[{"num": 1, "title": "Q1", "unexpected": 1}],
        )
    )
    assert cfg.url == "https://example.test" and cfg.question_entries[0].question_type == "single"
    assert cfg.questions_info and cfg.questions_info[0].title == "Q1"

    legacy = deserialize_runtime_config({"url": "https://example.test"})
    assert legacy.schema_version == 2 and legacy.ai_config_mode == "inherit"
    with pytest.raises(ValueError, match="不支持的配置版本"):
        deserialize_runtime_config({"schema_version": 3})

    secret_cfg = RuntimeConfig(ai_api_key="manual-export-key")
    assert "ai_api_key" not in serialize_runtime_config(secret_cfg)
    assert serialize_runtime_config(secret_cfg, include_secrets=True)["ai_api_key"] == (
        "manual-export-key"
    )


def test_question_entry_normalizes_text_modes_ranges_provider_and_dimensions() -> None:
    entry = deserialize_question_entry(
        dict(
            question_type="text",
            probabilities=[],
            texts=["答案"],
            rows="2",
            option_count="0",
            distribution_mode="custom",
            custom_weights=[0, "3"],
            survey_provider="unknown",
            provider_question_id=" q1 ",
            provider_page_id=" p1 ",
            ai_enabled=True,
            multi_text_blank_modes=["name", "bad", "integer"],
            multi_text_blank_ai_flags=[1, 0],
            multi_text_blank_int_ranges=[[1, 3], "", ["bad"]],
            text_random_mode="integer",
            text_random_int_range=["5", "9"],
            is_location=True,
            location_parts=["北京", "北京", "东城区"],
            dimension=" 未分组 ",
            psycho_bias="bad",
            question_id="local-id",
        )
    )
    assert_attrs(
        entry,
        dict(
            probabilities=[0, "3"],
            custom_weights=[0, "3"],
            survey_provider="wjx",
            provider_question_id="q1",
            provider_page_id="p1",
            multi_text_blank_modes=["name", "none", "integer"],
            multi_text_blank_ai_flags=[True, False],
            text_random_int_range=[5, 9],
            is_location=True,
            location_parts=["北京", "北京", "东城区"],
            dimension=None,
            psycho_bias="custom",
            question_id="local-id",
        ),
    )
    p = serialize_question_entry(entry)
    assert p["dimension"] is None and p["text_random_int_range"] == [5, 9]
    assert p["location_parts"] == ["北京", "北京", "东城区"] and p["question_id"] == "local-id"


def test_normalize_runtime_config_payload_covers_boundaries_and_invalid_values() -> None:
    cfg = normalize_runtime_config_payload(
        dict(
            url="https://wjx.cn/vm/demo.aspx",
            target="bad",
            threads="4",
            submit_interval=["1", "3"],
            answer_duration=["bad"],
            answer_datetime_window=["2026-02-10 09:00:00", "bad"],
            random_ip_enabled="yes",
            proxy_source="bad",
            custom_proxy_api="https://proxy.example",
            random_ua_enabled="false",
            random_ua_ratios=_ua(20, 20, 20),
            reverse_fill_format="bad",
            reverse_fill_start_row="-2",
            reverse_fill_threads="0",
            dimension_groups=["服务", "服务", "未分组"],
            ai_mode="bad",
            questions_info="bad",
            question_entries=[{"question_type": "single", "rows": "bad"}],
        )
    )
    assert_attrs(
        cfg,
        dict(
            target=1,
            threads=4,
            submit_interval=(1, 3),
            answer_duration=(60, 120),
            answer_datetime_window=("2026-02-10 09:00:00", ""),
            random_ip_enabled=True,
            proxy_source="default",
            random_ua_enabled=False,
            random_ua_ratios=_ua(33, 33, 34),
            reverse_fill_format="auto",
            reverse_fill_start_row=1,
            reverse_fill_threads=1,
            dimension_groups=["服务"],
            ai_mode="provider",
            questions_info=[],
        ),
    )
    assert len(cfg.question_entries) == 1 and cfg.question_entries[0].rows == 1


@pytest.mark.parametrize(
    ("payload", "attr", "expected"),
    [
        ({}, "proxy_source", "default"),
        ({"proxy_source": "bad"}, "proxy_source", "default"),
        ({"random_ip_enabled": True, "proxy_source": "default"}, "proxy_source", "default"),
        ({"random_ip_enabled": True, "proxy_source": "benefit"}, "proxy_source", "benefit"),
        ({"random_ip_enabled": True, "proxy_source": "custom"}, "proxy_source", "custom"),
        ({"answer_duration": 90}, "answer_duration", (81, 99)),
        ({"answer_duration": ["90"]}, "answer_duration", (81, 99)),
        ({"answer_duration": [180, 180]}, "answer_duration", (162, 198)),
        ({}, "answer_duration", (60, 120)),
        ({"answer_duration": 9999}, "answer_duration", (1620, 1800)),
        ({"answer_duration": [1200, 9999]}, "answer_duration", (1200, 1800)),
        ({"random_ua_ratios": {"wechat": 100, "unknown": 0}}, "random_ua_ratios", _ua(100, 0, 0)),
        ({"random_ua_ratios": {"wechat": 50, "unknown": 50}}, "random_ua_ratios", _ua(33, 33, 34)),
        ({"random_ua_ratios": _ua(200, -100, 0)}, "random_ua_ratios", _ua(33, 33, 34)),
        (
            {"random_ua_keys": ["pc_web"], "random_ua_ratios": _ua(0, 0, 100)},
            "random_ua_ratios",
            _ua(0, 0, 100),
        ),
    ],
)
def test_runtime_config_field_normalization(payload: dict, attr: str, expected) -> None:
    cfg = normalize_runtime_config_payload(payload)
    assert getattr(cfg, attr) == expected
    if payload.get("random_ip_enabled"):
        assert cfg.random_ip_enabled is True


def test_select_user_agent_from_ratios_and_default_fields_roundtrip() -> None:
    assert _select_user_agent_from_ratios({"wechat": 0, "mobile": 0}) is None
    assert _select_user_agent_from_ratios({"unknown": 1}) is None
    profile = _select_user_agent_from_ratios({"pc": 1})
    assert isinstance(profile, UserAgentProfile) and profile.ua and profile.label
    assert profile.category == "pc"

    rng, counts = random.Random(20260616), Counter()
    for _ in range(10000):
        picked = _select_user_agent_from_ratios(_ua(55, 34, 11), rng=rng)
        assert picked is not None
        counts[picked.category] += 1
    for key, target in (("wechat", 0.55), ("mobile", 0.34), ("pc", 0.11)):
        assert abs(counts[key] / 10000 - target) < 0.02

    default_cfg = RuntimeConfig(ai_api_key="ephemeral-secret")
    payload = serialize_runtime_config(default_cfg)
    assert "ai_api_key" not in payload
    assert ({f.name for f in fields(RuntimeConfig)} - {"ai_api_key"}).issubset(payload.keys())
    restored = deserialize_runtime_config(payload)
    assert restored.ai_api_key == ""
    for f in fields(RuntimeConfig):
        if f.name != "ai_api_key":
            assert getattr(restored, f.name) == getattr(default_cfg, f.name)
