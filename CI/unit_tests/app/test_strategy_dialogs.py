from __future__ import annotations

from PySide6.QtWidgets import QApplication
from qfluentwidgets import CheckBox
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.pages.workbench.strategy.dimension_panel import DimensionGroupingPanel
from software.ui.pages.workbench.strategy.rule_panel import ConditionRulePanel
from software.ui.pages.workbench.strategy.utils import (
    build_question_label,
    normalize_question_type_code,
    to_int,
    to_int_list,
)


def _questions() -> list[SurveyQuestionMeta]:
    return [
        SurveyQuestionMeta(num=1, title="性别", type_code="3", option_texts=["男", "女"]),
        SurveyQuestionMeta(num=2, title="满意度", type_code="4", option_texts=["高", "低"]),
        SurveyQuestionMeta(
            num=3,
            title="矩阵",
            type_code="6",
            row_texts=["服务", "价格"],
            option_texts=["好", "差"],
        ),
        SurveyQuestionMeta(num=4, title="填空", type_code="1", option_texts=[]),
    ]


def _select(combo, value: int) -> None:
    idx = combo.findData(value)
    assert idx >= 0
    combo.setCurrentIndex(idx)


def test_strategy_panels_display_visible_numbers_and_keep_selection_ids(qtbot) -> None:
    info = [
        SurveyQuestionMeta(num=9, display_num=8, title="服务", type_code="5",
                           option_texts=["1", "2", "3"]),
        SurveyQuestionMeta(num=10, display_num=9, title="价格", type_code="5",
                           option_texts=["1", "2", "3"]),
    ]
    entries = [QuestionEntry("scale", [1, 1, 1], question_num=q.num) for q in info]
    dimensions = DimensionGroupingPanel()
    qtbot.addWidget(dimensions)
    dimensions.set_entries(entries, info)
    assert [row["question_num"] for row in dimensions._build_question_rows()] == [8, 9]
    assert [entry.question_num for entry in dimensions._entries] == [9, 10]

    rules = ConditionRulePanel()
    qtbot.addWidget(rules)
    rules.set_questions_info(info)
    index = rules.condition_question_combo.findData(9)
    assert rules.condition_question_combo.itemText(index).startswith("第8题")
    _select(rules.condition_question_combo, 9)
    assert rules.condition_question_combo.currentData() == 9
    assert rules.target_question_combo.currentData() == 10
    assert rules.target_question_combo.currentText().startswith("第9题")


def test_rule_helpers() -> None:
    assert (to_int("12"), to_int("bad", 5), to_int_list(["2", -1, "x", 2, 0])) == (12, 5, [0, 2])
    assert normalize_question_type_code(None) == ""
    assert (
        build_question_label(SurveyQuestionMeta(num=1, title="", type_code="5", is_rating=True))
        == "第1题 [评价题]"
    )


def test_condition_rule_panel_inline_editor_and_preview(monkeypatch, qtbot) -> None:
    panel = ConditionRulePanel()
    qtbot.addWidget(panel)
    panel.set_questions_info(_questions())

    warnings: list[str] = []
    monkeypatch.setattr(panel, "_toast", lambda msg, _level="warning": warnings.append(msg))

    assert "第 1 步" in panel.preview_label.text()
    assert panel._build_rule_from_editor() is None and warnings[-1] == "请先选择前置题目"

    _select(panel.condition_question_combo, 1)
    target_nums = [
        panel.target_question_combo.itemData(i)
        for i in range(1, panel.target_question_combo.count())
    ]
    assert target_nums == [2, 3]
    assert panel.target_question_combo.currentData() == 2

    _select(panel.target_question_combo, 3)
    assert not panel.target_row_host.isHidden() and panel.target_row_combo.count() == 3
    assert panel._build_rule_from_editor() is None and warnings[-1] == "请先选择后续矩阵行"

    _select(panel.target_row_combo, 0)
    assert panel._build_rule_from_editor() is None and warnings[-1] == "请至少点选一个前置选项"

    panel._condition_pills[0].setChecked(True)
    assert panel._build_rule_from_editor() is None and warnings[-1] == "请至少点选一个后续选项"

    panel.condition_mode_seg.setCurrentItem("not_selected")
    panel.action_mode_seg.setCurrentItem("must_not_select")
    panel._target_pills[1].setChecked(True)
    assert "→" in panel.preview_label.text()
    panel._on_save_rule()

    rules = panel.get_rules()
    assert len(rules) == 1
    assert panel.rule_list.count() == 1
    assert "第1题" in panel.rule_list.item(0).text()
    expected = {
        "condition_question_num": 1,
        "condition_mode": "not_selected",
        "condition_option_indices": [0],
        "target_question_num": 3,
        "target_row_index": 0,
        "action_mode": "must_not_select",
        "target_option_indices": [1],
    }
    assert {k: rules[0][k] for k in expected} == expected


def test_dimension_grouping_panel_direct_check_and_no_top_level_flash(monkeypatch, qtbot) -> None:
    panel = DimensionGroupingPanel()
    qtbot.addWidget(panel)
    panel.show()
    info = [
        SurveyQuestionMeta(num=1, title="服务体验", type_code="5", option_texts=["1", "2", "3"]),
        SurveyQuestionMeta(num=2, title="价格感知", type_code="5", option_texts=["1", "2", "3"]),
    ]
    entries = [
        QuestionEntry("scale", [1, 1, 1], question_num=1, question_title="服务体验"),
        QuestionEntry("scale", [1, 1, 1], question_num=2, question_title="价格感知"),
    ]
    panel.set_entries(entries, info)
    assert panel.group_list.count() == 2
    assert panel.group_list.item(0).text() == "全部题目 (2)"
    assert panel.group_list.item(1).text() == "未分组 (2)"

    before_visible_windows = {w for w in QApplication.topLevelWidgets() if w.isVisible()}
    panel.name_edit.setText("体验")
    panel._on_add_dimension()
    after_visible_windows = {w for w in QApplication.topLevelWidgets() if w.isVisible()}
    assert after_visible_windows == before_visible_windows

    assert panel.get_dimension_groups() == ["体验"]
    assert panel.group_list.count() == 3
    checks = panel.question_container.findChildren(CheckBox)
    assert len(checks) == 2

    checks[0].setChecked(True)
    assert panel._entries[0].dimension == "体验"
    assert panel.group_list.item(1).text() == "未分组 (1)"
    assert panel.group_list.item(2).text() == "体验 (1)"

    shown_actions: list[list[str]] = []
    monkeypatch.setattr(
        "software.ui.pages.workbench.strategy.dimension_panel.RoundMenu.exec",
        lambda self_menu, *_args, **_kwargs: shown_actions.append(
            [a.text() for a in self_menu.actions()]
        ),
    )
    panel.group_list.setCurrentRow(0)
    all_rect = panel.group_list.visualItemRect(panel.group_list.item(0))
    panel._on_group_context_menu(all_rect.center())
    assert shown_actions == []

    custom_rect = panel.group_list.visualItemRect(panel.group_list.item(2))
    panel._on_group_context_menu(custom_rect.center())
    assert panel.group_list.currentRow() == 2
    assert shown_actions == [["重命名维度", "删除维度"]]

    monkeypatch.setattr(
        "software.ui.pages.workbench.strategy.dimension_panel.MessageBox.exec",
        lambda _self: True,
    )
    panel._on_delete_dimension()
    after_delete_windows = {w for w in QApplication.topLevelWidgets() if w.isVisible()}
    assert after_delete_windows == before_visible_windows
    assert panel.get_dimension_groups() == []
    assert panel._entries[0].dimension is None
