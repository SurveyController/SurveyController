from __future__ import annotations

import pytest
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta

import software.core.scheduled_ai_review as review_module
from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.core.scheduled_ai_review import (
    ScheduledAIReviewAnswer,
    ScheduledAIReviewIssue,
    ScheduledAIReviewResult,
    apply_ai_review_to_entries_and_report,
    areview_scheduled_prefill,
    build_scheduled_ai_review_payload,
    parse_scheduled_ai_review_response,
)
from software.core.scheduled_prefill import apply_prefill_rules_to_survey


def _make_sample_prefill():
    definition = SurveyDefinition(
        provider="wjx",
        title="社团招新定时报名",
        questions=(
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=2,
                title="意向部门",
                type_code="3",
                options=2,
                option_texts=["宣传部", "技术部"],
            ),
            SurveyQuestionMeta(
                num=3,
                title="可参加时间",
                type_code="4",
                options=2,
                option_texts=["周六", "周日"],
            ),
            SurveyQuestionMeta(num=4, title="自我介绍", type_code="1", is_text_like=True),
        ),
        allow_weixin=True,
    )
    rules = [
        {"keyword": "姓名", "answer": "张三"},
        {"keyword": "意向部门", "answer": "宣传部"},
    ]
    questions_info, entries, report = apply_prefill_rules_to_survey(
        definition,
        rules,
        survey_url="https://v.wjx.cn/vm/demo123.aspx",
    )
    return definition, rules, questions_info, entries, report


def test_parse_scheduled_ai_review_response_handles_answers_and_issues() -> None:
    approved = parse_scheduled_ai_review_response(
        '{"approved": true, "summary": "已复核并补全", '
        '"answers": [{"question_num": 3, "answer": ["周六", "周日"]}, '
        '{"question_num": 4, "answer": "热爱技术"}], "issues": []}'
    )
    assert approved.approved is True
    assert approved.summary == "已复核并补全"
    assert approved.answers == (
        ScheduledAIReviewAnswer(question_num=3, answer=["周六", "周日"]),
        ScheduledAIReviewAnswer(question_num=4, answer="热爱技术"),
    )
    assert approved.issues == ()

    rejected = parse_scheduled_ai_review_response(
        '```json\n{"approved": true, "summary": "第2题存在问题", '
        '"issues": [{"question_num": 2, "reason": "所选部门与规则不一致"}]}\n```'
    )
    assert rejected.approved is False
    assert rejected.issues == (
        ScheduledAIReviewIssue(question_num=2, reason="所选部门与规则不一致"),
    )

    with pytest.raises(ValueError, match="合法 JSON"):
        parse_scheduled_ai_review_response("这不是 JSON")


def test_build_payload_and_apply_ai_answers_to_entries_and_report() -> None:
    definition, rules, questions_info, entries, report = _make_sample_prefill()
    payload = build_scheduled_ai_review_payload(
        survey_title=definition.title,
        questions_info=questions_info,
        entries=entries,
        report=report,
        rules=rules,
    )
    assert "社团招新定时报名" in payload
    assert "姓名 => 张三" in payload
    assert "第2题 [single/" in payload
    assert "未命中规则（需 AI 补全）" in payload

    review = ScheduledAIReviewResult(
        approved=True,
        summary="已修正第2题并补全第3、4题",
        answers=(
            ScheduledAIReviewAnswer(question_num=2, answer="技术部"),
            ScheduledAIReviewAnswer(question_num=3, answer=["周六", "周日"]),
            ScheduledAIReviewAnswer(question_num=4, answer="擅长开发"),
        ),
    )
    updated = apply_ai_review_to_entries_and_report(questions_info, entries, report, review)
    assert updated.matched_questions == 4
    assert updated.unmatched_question_nums == ()
    assert updated.failed_items == ()
    assert entries[1].custom_weights == [0.0, 100.0]
    assert entries[2].custom_weights == [100.0, 100.0]
    assert entries[3].texts == ["擅长开发"]


@pytest.mark.asyncio
async def test_areview_scheduled_prefill_uses_custom_system_prompt(monkeypatch) -> None:
    definition, rules, questions_info, entries, report = _make_sample_prefill()
    captured: dict[str, object] = {}

    async def fake_completion(user_prompt: str, **kwargs):
        captured["user_prompt"] = user_prompt
        captured["kwargs"] = kwargs
        return '{"approved": true, "summary": "通过", "answers": [], "issues": []}'

    monkeypatch.setattr(review_module, "acall_ai_completion", fake_completion)
    base_config = RuntimeConfig(
        ai_config_mode="override",
        ai_provider="custom",
        ai_api_key="sk-test",
        ai_base_url="https://example.test/v1",
        ai_api_protocol="responses",
        ai_model="demo-model",
        scheduled_ai_review_enabled=True,
        scheduled_ai_review_system_prompt="自定义定时复核提示词",
    )

    result = await areview_scheduled_prefill(
        survey_title=definition.title,
        questions_info=questions_info,
        entries=entries,
        report=report,
        rules=rules,
        base_config=base_config,
    )

    assert result.approved is True
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["system_prompt"] == "自定义定时复核提示词"
    assert kwargs["config"] == {
        "ai_mode": "provider",
        "provider": "custom",
        "api_key": "sk-test",
        "base_url": "https://example.test/v1",
        "api_protocol": "responses",
        "model": "demo-model",
    }


def test_scheduled_ai_review_config_roundtrips_and_enforces_exclusivity() -> None:
    cfg = RuntimeConfig(
        scheduled_ai_review_enabled=True,
        scheduled_wait_manual_completion=True,
        scheduled_ai_review_system_prompt="自定义复核提示词",
    )
    payload = serialize_runtime_config(cfg)
    assert payload["scheduled_ai_review_enabled"] is True
    assert payload["scheduled_ai_review_system_prompt"] == "自定义复核提示词"

    restored = deserialize_runtime_config(payload)
    assert restored.scheduled_ai_review_enabled is True
    assert restored.scheduled_wait_manual_completion is False
    assert restored.scheduled_ai_review_system_prompt == "自定义复核提示词"
