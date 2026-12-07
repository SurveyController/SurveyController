from __future__ import annotations

from collections import Counter

import pytest
from surveycore.core.questions.schema import QuestionEntry
from surveycore.core.reverse_fill.schema import REVERSE_FILL_FORMAT_WJX_SEQUENCE
from surveycore.providers.contracts import SurveyQuestionMeta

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
)
from software.core.config.schema import RuntimeConfig


class ConfigCodecTests:
    def test_default_user_agent_is_pc_web(self) -> None:
        assert USER_AGENT_PRESETS["pc_web"]["ua"] == DEFAULT_USER_AGENT
        assert "Windows NT" in DEFAULT_USER_AGENT

    def test_runtime_config_roundtrip_keeps_reverse_fill_fields(self) -> None:
        config = RuntimeConfig(
            reverse_fill_enabled=True,
            reverse_fill_source_path="D:/demo.xlsx",
            reverse_fill_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
            reverse_fill_start_row=3,
            reverse_fill_threads=4,
        )
        payload = serialize_runtime_config(config)
        restored = deserialize_runtime_config(payload)
        assert restored.reverse_fill_enabled
        assert restored.reverse_fill_source_path == "D:/demo.xlsx"
        assert restored.reverse_fill_format == REVERSE_FILL_FORMAT_WJX_SEQUENCE
        assert restored.reverse_fill_start_row == 3
        assert restored.reverse_fill_threads == 4

    def test_runtime_config_roundtrip_keeps_answer_datetime_window(self) -> None:
        config = RuntimeConfig(
            answer_datetime_window=("2026-02-10 09:00:00", "2026-02-10 10:00:00")
        )
        payload = serialize_runtime_config(config)
        restored = deserialize_runtime_config(payload)
        assert payload["answer_datetime_window"] == ("2026-02-10 09:00:00", "2026-02-10 10:00:00")
        assert restored.answer_datetime_window == ("2026-02-10 09:00:00", "2026-02-10 10:00:00")

    def test_runtime_config_roundtrip_keeps_questions_info_provider_metadata(self) -> None:
        config = RuntimeConfig(
            survey_provider="qq",
            questions_info=[
                SurveyQuestionMeta(
                    num=3,
                    title="联系方式",
                    type_code="1",
                    provider="qq",
                    provider_question_id="question-3",
                    provider_page_id="page-2",
                    provider_type="text",
                    option_texts=["姓名", "电话"],
                    required=True,
                    logic_parse_status="unknown",
                    question_media=[
                        {
                            "kind": "image",
                            "scope": "title",
                            "index": None,
                            "source_url": "https://example.com/q3.png",
                            "label": "题干图",
                        }
                    ],
                )
            ],
        )
        payload = serialize_runtime_config(config)
        restored = deserialize_runtime_config(payload)
        assert payload["questions_info"][0]["provider_question_id"] == "question-3"
        assert payload["questions_info"][0]["provider_page_id"] == "page-2"
        assert payload["questions_info"][0]["provider_type"] == "text"
        assert payload["questions_info"][0]["required"]
        assert payload["questions_info"][0]["logic_parse_status"] == "unknown"
        assert (
            payload["questions_info"][0]["question_media"][0]["source_url"]
            == "https://example.com/q3.png"
        )
        assert len(restored.questions_info or []) == 1
        restored_info = restored.questions_info[0]
        restored_info.question_id = "local-question-id"
        serialized_with_id = serialize_runtime_config(restored)
        restored_with_id = deserialize_runtime_config(serialized_with_id)
        assert restored_with_id.questions_info[0].question_id == "local-question-id"
        assert restored_info.provider == "qq"
        assert restored_info.provider_question_id == "question-3"
        assert restored_info.provider_page_id == "page-2"
        assert restored_info.provider_type == "text"
        assert restored_info.required
        assert restored_info.logic_parse_status == "unknown"
        assert restored_info.question_media[0]["label"] == "题干图"

    def test_build_runtime_config_snapshot_returns_detached_copies(self) -> None:
        config = RuntimeConfig(
            survey_provider="wjx",
            answer_rules=[{"question_num": 1, "equals": [0]}],
            dimension_groups=["情绪维度"],
            question_entries=[
                QuestionEntry(
                    question_type="single",
                    probabilities=[60.0, 40.0],
                    texts=["A", "B"],
                    option_count=2,
                    question_num=1,
                )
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
        snapshot = build_runtime_config_snapshot(config)
        assert snapshot is not config
        assert snapshot.question_entries is not config.question_entries
        assert snapshot.questions_info is not config.questions_info
        assert snapshot.question_entries[0] is not config.question_entries[0]
        assert snapshot.questions_info[0] is not config.questions_info[0]
        snapshot.question_entries[0].texts[0] = "已修改"
        snapshot.questions_info[0].option_texts[0] = "已修改"
        snapshot.answer_rules[0]["equals"][0] = 9
        snapshot.dimension_groups[0] = "新维度"
        assert config.question_entries[0].texts[0] == "A"
        assert config.questions_info[0].option_texts[0] == "A"
        assert config.answer_rules[0]["equals"][0] == 0
        assert config.dimension_groups[0] == "情绪维度"

    def test_unknown_fields_are_ignored(self) -> None:
        config = normalize_runtime_config_payload(
            {
                "url": "https://example.test",
                "unknown_field": 1,
                "question_entries": [{"question_type": "single", "unexpected": 1}],
                "questions_info": [{"num": 1, "title": "Q1", "unexpected": 1}],
            }
        )
        assert config.url == "https://example.test"
        assert config.question_entries[0].question_type == "single"
        assert config.questions_info[0].title == "Q1"

    def test_config_schema_version_migrates_legacy_and_rejects_future(self) -> None:
        legacy = deserialize_runtime_config({"url": "https://example.test"})
        assert legacy.schema_version == 2
        assert legacy.ai_config_mode == "inherit"

        with pytest.raises(ValueError, match="不支持的配置版本"):
            deserialize_runtime_config({"schema_version": 3})

    def test_ai_override_is_an_explicit_config_intent(self) -> None:
        config = RuntimeConfig(ai_config_mode="override", ai_model="model-a")
        restored = deserialize_runtime_config(serialize_runtime_config(config))

        assert restored.ai_config_mode == "override"
        assert restored.ai_model == "model-a"

    def test_runtime_config_export_excludes_key_by_default_and_allows_explicit_export(self) -> None:
        config = RuntimeConfig(ai_api_key="manual-export-key")

        assert "ai_api_key" not in serialize_runtime_config(config)
        assert (
            serialize_runtime_config(config, include_secrets=True)["ai_api_key"]
            == "manual-export-key"
        )

    def test_question_entry_normalizes_text_modes_ranges_provider_and_dimensions(self) -> None:
        entry = deserialize_question_entry(
            {
                "question_type": "text",
                "probabilities": [],
                "texts": ["答案"],
                "rows": "2",
                "option_count": "0",
                "distribution_mode": "custom",
                "custom_weights": [0, "3"],
                "survey_provider": "unknown",
                "provider_question_id": " q1 ",
                "provider_page_id": " p1 ",
                "ai_enabled": True,
                "multi_text_blank_modes": ["name", "bad", "integer"],
                "multi_text_blank_ai_flags": [1, 0],
                "multi_text_blank_int_ranges": [[1, 3], "", ["bad"]],
                "text_random_mode": "integer",
                "text_random_int_range": ["5", "9"],
                "is_location": True,
                "location_parts": ["北京", "北京", "东城区"],
                "dimension": " 未分组 ",
                "psycho_bias": "bad",
            }
        )

        assert entry.probabilities == [0, "3"]
        assert entry.custom_weights == [0, "3"]
        assert entry.survey_provider == "wjx"
        assert entry.provider_question_id == "q1"
        assert entry.provider_page_id == "p1"
        assert entry.multi_text_blank_modes == ["name", "none", "integer"]
        assert entry.multi_text_blank_ai_flags == [True, False]
        assert entry.text_random_int_range == [5, 9]
        assert entry.is_location is True
        assert entry.location_parts == ["北京", "北京", "东城区"]
        assert entry.dimension is None
        assert entry.psycho_bias == "custom"

        payload = serialize_question_entry(entry)
        assert payload["dimension"] is None
        assert payload["text_random_int_range"] == [5, 9]
        assert payload["location_parts"] == ["北京", "北京", "东城区"]

    def test_question_id_survives_question_entry_roundtrip(self) -> None:
        entry = deserialize_question_entry(
            {"question_type": "single", "probabilities": [1], "question_id": "local-id"}
        )

        assert entry.question_id == "local-id"
        assert serialize_question_entry(entry)["question_id"] == "local-id"

    def test_normalize_runtime_config_payload_covers_boundaries_and_invalid_values(self) -> None:
        cfg = normalize_runtime_config_payload(
            {
                "url": "https://wjx.cn/vm/demo.aspx",
                "target": "bad",
                "threads": "4",
                "submit_interval": ["1", "3"],
                "answer_duration": ["bad"],
                "answer_datetime_window": ["2026-02-10 09:00:00", "bad"],
                "random_ip_enabled": "yes",
                "proxy_source": "bad",
                "custom_proxy_api": "https://proxy.example",
                "random_ua_enabled": "false",
                "random_ua_ratios": {"wechat": 20, "mobile": 20, "pc": 20},
                "reverse_fill_format": "bad",
                "reverse_fill_start_row": "-2",
                "reverse_fill_threads": "0",
                "dimension_groups": ["服务", "服务", "未分组"],
                "ai_mode": "bad",
                "questions_info": "bad",
                "question_entries": [{"question_type": "single", "rows": "bad"}],
            }
        )

        assert cfg.target == 1
        assert cfg.threads == 4
        assert cfg.submit_interval == (1, 3)
        assert cfg.answer_duration == (60, 120)
        assert cfg.answer_datetime_window == ("2026-02-10 09:00:00", "")
        assert cfg.random_ip_enabled is True
        assert cfg.proxy_source == "default"
        assert cfg.random_ua_enabled is False
        assert cfg.random_ua_ratios == {"wechat": 33, "mobile": 33, "pc": 34}
        assert cfg.reverse_fill_format == "auto"
        assert cfg.reverse_fill_start_row == 1
        assert cfg.reverse_fill_threads == 1
        assert cfg.dimension_groups == ["服务"]
        assert cfg.ai_mode == "provider"
        assert cfg.questions_info == []
        assert len(cfg.question_entries) == 1
        assert cfg.question_entries[0].rows == 1

    def test_random_ip_enabled_survives_official_proxy_sources(self) -> None:
        for source in ("default", "benefit", "custom"):
            cfg = normalize_runtime_config_payload(
                {
                    "random_ip_enabled": True,
                    "proxy_source": source,
                }
            )

            assert cfg.random_ip_enabled is True
            assert cfg.proxy_source == source

    def test_runtime_config_payload_defaults_proxy_source_to_default(self) -> None:
        assert normalize_runtime_config_payload({}).proxy_source == "default"
        assert normalize_runtime_config_payload({"proxy_source": "bad"}).proxy_source == "default"

    def test_answer_duration_legacy_single_value_expands_to_10_percent_range(self) -> None:
        assert normalize_runtime_config_payload({"answer_duration": 90}).answer_duration == (81, 99)
        assert normalize_runtime_config_payload({"answer_duration": ["90"]}).answer_duration == (
            81,
            99,
        )
        assert normalize_runtime_config_payload(
            {"answer_duration": [180, 180]}
        ).answer_duration == (
            162,
            198,
        )
        assert normalize_runtime_config_payload({}).answer_duration == (60, 120)
        assert normalize_runtime_config_payload({"answer_duration": 9999}).answer_duration == (
            1620,
            1800,
        )
        assert normalize_runtime_config_payload(
            {"answer_duration": [1200, 9999]}
        ).answer_duration == (
            1200,
            1800,
        )

    def test_random_ua_ratio_normalization_ignores_unknown_keys_and_rejects_invalid_values(
        self,
    ) -> None:
        assert normalize_runtime_config_payload(
            {"random_ua_ratios": {"wechat": 100, "unknown": 0}}
        ).random_ua_ratios == {"wechat": 100, "mobile": 0, "pc": 0}
        assert normalize_runtime_config_payload(
            {"random_ua_ratios": {"wechat": 50, "unknown": 50}}
        ).random_ua_ratios == {"wechat": 33, "mobile": 33, "pc": 34}
        assert normalize_runtime_config_payload(
            {"random_ua_ratios": {"wechat": 200, "mobile": -100, "pc": 0}}
        ).random_ua_ratios == {"wechat": 33, "mobile": 33, "pc": 34}

    def test_random_ua_legacy_keys_are_ignored(self) -> None:
        config = normalize_runtime_config_payload(
            {
                "random_ua_keys": ["pc_web"],
                "random_ua_ratios": {"wechat": 0, "mobile": 0, "pc": 100},
            }
        )
        assert config.random_ua_ratios == {"wechat": 0, "mobile": 0, "pc": 100}

    def test_select_user_agent_from_ratios_handles_empty_unknown_and_valid_devices(self) -> None:
        assert _select_user_agent_from_ratios({"wechat": 0, "mobile": 0}) is None
        profile = _select_user_agent_from_ratios({"pc": 1})
        assert isinstance(profile, UserAgentProfile)
        assert profile.ua
        assert profile.label
        assert profile.category == "pc"
        assert _select_user_agent_from_ratios({"unknown": 1}) is None

    def test_select_user_agent_from_ratios_distribution_tracks_weights(self) -> None:
        rng = __import__("random").Random(20260616)
        counts = Counter()

        for _ in range(10000):
            profile = _select_user_agent_from_ratios(
                {"wechat": 55, "mobile": 34, "pc": 11},
                rng=rng,
            )
            assert profile is not None
            counts[profile.category] += 1

        assert abs(counts["wechat"] / 10000 - 0.55) < 0.02
        assert abs(counts["mobile"] / 10000 - 0.34) < 0.02
        assert abs(counts["pc"] / 10000 - 0.11) < 0.02

    def test_runtime_config_default_fields_roundtrip_and_redact_secrets(self) -> None:
        from dataclasses import fields

        default_cfg = RuntimeConfig(ai_api_key="ephemeral-secret")
        payload = serialize_runtime_config(default_cfg)
        assert "ai_api_key" not in payload
        expected_fields = {f.name for f in fields(RuntimeConfig)} - {"ai_api_key"}
        assert expected_fields.issubset(payload.keys())
        restored = deserialize_runtime_config(payload)
        assert restored.ai_api_key == ""
        for field_info in fields(RuntimeConfig):
            if field_info.name == "ai_api_key":
                continue
            assert getattr(restored, field_info.name) == getattr(default_cfg, field_info.name)
