from __future__ import annotations

from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta

from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.core.config.user_agents import WECHAT_ONLY_USER_AGENT_RATIOS
from software.core.scheduled_prefill import (
    apply_prefill_rules_to_survey,
    build_scheduled_submit_config,
    normalize_scheduled_prefill_rules,
)


def _sample_definition() -> SurveyDefinition:
    questions = (
        SurveyQuestionMeta(
            num=1,
            title="1. 您的姓名*",
            type_code="1",
            is_text_like=True,
        ),
        SurveyQuestionMeta(
            num=2,
            title="2. 您的学号",
            type_code="1",
            is_text_like=True,
        ),
        SurveyQuestionMeta(
            num=3,
            title="3. 请选择第一志愿部门",
            type_code="3",
            options=3,
            option_texts=["宣传部", "技术部", "其他"],
            fillable_options=[2],
        ),
        SurveyQuestionMeta(
            num=4,
            title="4. 您可参加的时间段（多选）",
            type_code="4",
            options=3,
            option_texts=["周六上午", "周六下午", "周日下午"],
        ),
        SurveyQuestionMeta(
            num=5,
            title="5. 个人联系方式",
            type_code="9",
            is_multi_text=True,
            text_inputs=2,
            text_input_labels=["手机号", "微信号"],
        ),
        SurveyQuestionMeta(
            num=6,
            title="6. 所在地区",
            type_code="1",
            is_location=True,
            is_text_like=True,
        ),
        SurveyQuestionMeta(
            num=7,
            title="7. 我已阅读并同意本次报名知情同意书",
            type_code="3",
            options=2,
            option_texts=["不同意", "我已阅读并同意"],
        ),
    )
    return SurveyDefinition(
        provider="wjx",
        title="2026 社团招新抢志愿",
        questions=questions,
        allow_weixin=True,
    )


def test_apply_prefill_rules_matches_multiple_question_types_without_auto_agreement():
    definition = _sample_definition()
    rules = [
        {"keyword": "姓名", "answer": "张三"},
        {"keyword": "学号", "answer": "20260001"},
        {"keyword": "第一志愿", "answer": "其他::外联部"},
        {"keyword": "时间段", "answer": "周六上午|周日下午"},
        {"keyword": "手机", "answer": "13800138000"},
        {"keyword": "微信", "answer": "zhangsan_wx"},
        {"keyword": "地区", "answer": "北京市/北京市/海淀区"},
    ]

    questions_info, entries, report = apply_prefill_rules_to_survey(
        definition,
        rules,
        survey_url="https://v.wjx.cn/vm/demo123.aspx",
    )

    assert len(questions_info) == 7
    assert len(entries) == 7
    assert report.total_questions == 7
    assert report.matched_questions == 5
    assert report.unmatched_question_nums == (4, 7)
    assert report.failed_items == ()

    assert entries[0].texts == ["张三"]
    assert entries[0].text_random_mode == "none"
    assert entries[1].texts == ["20260001"]

    assert entries[2].custom_weights == [0.0, 0.0, 100.0]
    assert entries[2].option_fill_texts == ["", "", "外联部"]

    assert entries[4].texts == ["13800138000", "zhangsan_wx"]

    assert entries[5].location_parts == ["北京市", "北京市", "海淀区"]

    assert entries[6].custom_weights != [0.0, 100.0]


def test_apply_prefill_rules_reports_unmatched_or_ambiguous_rule_without_auto_agree():
    definition = SurveyDefinition(
        provider="wjx",
        title="隐私协议与部门选择",
        questions=(
            SurveyQuestionMeta(
                num=1,
                title="1. 隐私保护条款确认",
                type_code="3",
                options=2,
                option_texts=["我同意", "我不同意"],
            ),
            SurveyQuestionMeta(
                num=2,
                title="2. 志愿部门",
                type_code="3",
                options=2,
                option_texts=["部门甲", "部门乙"],
            ),
        ),
        allow_weixin=True,
    )

    _, entries, report = apply_prefill_rules_to_survey(
        definition,
        [
            {"keyword": "隐私", "answer": "不同意提交"},
            {"keyword": "志愿部门", "answer": "部门"},
        ],
        survey_url="https://v.wjx.cn/vm/demo123.aspx",
    )

    assert report.matched_questions == 0
    assert [item.question_num for item in report.failed_items] == [1, 2]
    assert report.failed_items[0].error_detail == "未找到匹配选项"
    assert "无法唯一" in report.failed_items[1].error_detail
    assert entries[0].custom_weights != [100.0, 0.0]


def test_build_scheduled_submit_config_enforces_wechat_ua_100_and_single_submit():
    definition = _sample_definition()
    questions_info, entries, _ = apply_prefill_rules_to_survey(
        definition,
        [{"keyword": "姓名", "answer": "张三"}],
        survey_url="https://v.wjx.cn/vm/demo123.aspx",
    )
    base_cfg = RuntimeConfig(
        url="https://v.wjx.cn/vm/demo123.aspx",
        target=50,
        threads=8,
        answer_duration=(1, 3),
        random_ua_enabled=False,
        random_ua_ratios={"wechat": 10, "mobile": 40, "pc": 50},
        reverse_fill_enabled=True,
    )

    submit_cfg = build_scheduled_submit_config(
        base_cfg,
        url="https://v.wjx.cn/vm/demo123.aspx",
        definition=definition,
        questions_info=questions_info,
        question_entries=entries,
        rules=[{"keyword": "姓名", "answer": "张三"}],
    )

    assert submit_cfg.target == 1
    assert submit_cfg.threads == 1
    assert submit_cfg.max_submit_attempts == 1
    assert submit_cfg.answer_duration == (1, 3)
    assert submit_cfg.reverse_fill_enabled is False
    assert submit_cfg.allow_weixin is True
    assert submit_cfg.weixin_only is True
    assert submit_cfg.weixin_random_ua_enabled is True
    assert submit_cfg.weixin_random_ua_ratios == WECHAT_ONLY_USER_AGENT_RATIOS
    assert submit_cfg.random_ua_enabled is True
    assert submit_cfg.random_ua_ratios == {"wechat": 100, "mobile": 0, "pc": 0}
    assert submit_cfg.scheduled_prefill_rules == [{"keyword": "姓名", "answer": "张三"}]

    override_cfg = build_scheduled_submit_config(
        base_cfg,
        url="https://v.wjx.cn/vm/demo123.aspx",
        definition=definition,
        questions_info=questions_info,
        question_entries=entries,
        rules=[{"keyword": "姓名", "answer": "张三"}],
        answer_duration_override=(0, 0),
    )
    assert override_cfg.answer_duration == (0, 0)


def test_runtime_config_codec_preserves_scheduled_prefill_rules():
    cfg = RuntimeConfig(
        url="https://v.wjx.cn/vm/demo123.aspx",
        scheduled_prefill_rules=normalize_scheduled_prefill_rules(
            [
                {"keyword": "姓名", "answer": "李四"},
                {"keyword": "   ", "answer": "   "},
                {"keyword": "志愿", "answer": "技术部"},
            ]
        ),
        scheduled_wait_manual_completion=False,
    )

    payload = serialize_runtime_config(cfg)
    restored = deserialize_runtime_config(payload)

    assert restored.scheduled_prefill_rules == [
        {"keyword": "姓名", "answer": "李四"},
        {"keyword": "志愿", "answer": "技术部"},
    ]
    assert restored.scheduled_wait_manual_completion is False
