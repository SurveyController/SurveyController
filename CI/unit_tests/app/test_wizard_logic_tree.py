from __future__ import annotations

import pytest
from surveycore.providers.contracts import (
    LOGIC_PARSE_STATUS_COMPLETE,
    LOGIC_PARSE_STATUS_INCOMPLETE,
    LOGIC_PARSE_STATUS_UNKNOWN,
    SurveyQuestionMeta,
)

from software.ui.pages.workbench.question_editor.wizard_logic_tree import build_logic_tree_state


def test_build_logic_tree_state_positive_and_negative_conditions() -> None:
    state = build_logic_tree_state(
        [
            SurveyQuestionMeta(
                num=1,
                title="入口题",
                page=1,
                option_texts=["A", "B"],
                has_dependent_display_logic=True,
                controls_display_targets=[
                    {"condition_option_indices": [0], "target_question_num": 2}
                ],
                has_jump=True,
                jump_rules=[{"option_index": 1, "jumpto": 9}],
                logic_parse_status=LOGIC_PARSE_STATUS_COMPLETE,
            ),
            SurveyQuestionMeta(
                num=2,
                title="条件题",
                page=1,
                option_texts=["是", "否"],
                has_display_condition=True,
                display_conditions=[{"condition_question_num": 1, "condition_option_indices": [0]}],
                logic_parse_status=LOGIC_PARSE_STATUS_COMPLETE,
            ),
        ]
    )
    assert (
        not state.has_unknown_logic
        and state.page_map == {1: [0, 1]}
        and len(state.relations[0]) == 2
    )
    assert "第1题选中“A”" in state.inbound_summary[1]
    assert "显示 第2题" in state.outbound_summary[0] and "跳转 结束" in state.outbound_summary[0]
    assert "入口题" in state.search_text[0] and "第1题选中“a”" in state.search_text[1]

    neg = build_logic_tree_state(
        [
            SurveyQuestionMeta(
                num=1,
                title="入口",
                option_texts=["甲"],
                controls_display_targets=[
                    {
                        "condition_mode": "not_selected",
                        "condition_option_indices": [0],
                        "target_question_num": 2,
                    }
                ],
            ),
            SurveyQuestionMeta(
                num=2,
                title="条件题",
                display_conditions=[
                    {
                        "condition_mode": "not_selected",
                        "condition_option_indices": [0],
                        "condition_question_num": 1,
                    }
                ],
                jump_rules=[
                    {
                        "condition_mode": "text_not_equals",
                        "condition_value": "乙",
                        "rejects_survey": True,
                        "jumpto": 3,
                    }
                ],
            ),
        ]
    )
    assert neg.inbound_summary[1] == "第1题未选中“甲”"
    assert neg.relations[0][0].label == "未选中“甲” -> 显示第2题"
    assert neg.relations[1][0].label == "答案不等于“乙” -> 拒收"
    assert neg.outbound_summary[1] == "跳转 拒收"


@pytest.mark.parametrize("status", [LOGIC_PARSE_STATUS_UNKNOWN, LOGIC_PARSE_STATUS_INCOMPLETE])
def test_build_logic_tree_state_marks_unknown_logic(status) -> None:
    state = build_logic_tree_state(
        [SurveyQuestionMeta(num=1, title="普通题", page=1, logic_parse_status=status)]
    )
    assert state.has_unknown_logic and state.inbound_summary[0] == "始终显示"
    assert state.outbound_summary[0] == "无"


def test_logic_labels_use_display_numbers_and_keep_internal_targets() -> None:
    source = SurveyQuestionMeta(
        num=10,
        display_num=9,
        title="入口",
        option_texts=["A"],
        controls_display_targets=[{"condition_option_indices": [0], "target_question_num": 13}],
        jump_rules=[{"option_index": 0, "jumpto": 13}],
    )
    target = SurveyQuestionMeta(
        num=13,
        display_num=11,
        title="请选择",
        display_conditions=[{"condition_question_num": 10, "condition_option_indices": [0]}],
    )
    state = build_logic_tree_state([source, target])
    assert state.relations[0][0].label == "选中“A” -> 显示第11题"
    assert state.relations[0][1].label == "选中“A” -> 第11题"
    assert all(relation.target_question_num == 13 for relation in state.relations[0])
    assert all(relation.target_index == 1 for relation in state.relations[0])
    assert state.inbound_summary[1] == "第9题选中“A”；第9题选中“A”后跳到本题"
    assert state.outbound_summary[0] == "显示 第11题；跳转 第11题"
