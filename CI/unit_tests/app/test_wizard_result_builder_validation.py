from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QButtonGroup, QRadioButton
from qfluentwidgets import LineEdit, PlainTextEdit
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.utils import OPTION_FILL_AI_TOKEN
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import init_wizard_host_maps
from software.ui.pages.workbench.question_editor import wizard_result_builder as builder
from software.ui.pages.workbench.question_editor import wizard_validation as validation


def _line(text: str) -> LineEdit:
    edit = LineEdit()
    edit.setText(text)
    return edit


def _rg(checked_id: int) -> QButtonGroup:
    group = QButtonGroup()
    for bid in range(5):
        btn = QRadioButton()
        group.addButton(btn, bid)
        if bid == checked_id:
            btn.setChecked(True)
    return group


def _sl(v: int):
    return SimpleNamespace(value=lambda: v)


def _chk(v: bool):
    return SimpleNamespace(isChecked=lambda: v)


def _cmb(v: str):
    return SimpleNamespace(currentData=lambda: v, currentText=lambda: v, currentRouteKey=lambda: v)


class _Host:
    def __init__(self, **overrides) -> None:
        init_wizard_host_maps(self)
        self.entries = [QuestionEntry("single", [1, 1], question_num=1, dimension="体验")]
        self.errors: list[tuple[str, int, object]] = []
        for k, v in overrides.items():
            setattr(self, k, v)

    def _format_question_label(self, idx: int) -> str:
        return f"第{idx + 1}题"

    def _get_entry_info(self, _idx: int):
        return SurveyQuestionMeta(
            num=1, title="Q1", type_code="6", options=2, row_texts=["服务" * 10]
        )

    def _show_validation_error(self, msg: str, idx: int, focus_widget=None) -> None:
        self.errors.append((msg, idx, focus_widget))

    def get_multi_text_blank_modes(self):
        return builder.get_multi_text_blank_modes(self)


def test_wizard_result_builder_collects_normal_and_option_fill_results(qtbot) -> None:
    host = _Host(
        slider_map={0: [_sl(10), _sl(-3)]},
        matrix_row_slider_map={1: [[_sl(0), _sl(5)], [_sl(2), _sl(0)]]},
        text_edit_map={
            0: [_line(" A "), _line("")],
            1: [[_line("r1"), _line("c2")], [_line(""), _line("")]],
        },
        text_random_mode_map={0: "none", 1: "integer"},
        text_random_int_min_edit_map={1: _line("3")},
        text_random_int_max_edit_map={1: _line("7")},
        multi_text_blank_radio_groups={2: [_rg(1), _rg(4), _rg(0)]},
        multi_text_blank_integer_range_edits={
            2: [(_line(""), _line("")), (_line("1"), _line("9"))]
        },
        multi_text_blank_ai_checkboxes={2: [_chk(True), _chk(False)]},
        ai_check_map={0: _chk(True), 1: _chk(True)},
        attached_select_slider_map={
            0: [
                {
                    "option_index": 1,
                    "option_text": "选项",
                    "select_options": ["A", "B"],
                    "sliders": [_sl(0), _sl(4)],
                }
            ]
        },
        bias_preset_map={0: _cmb("left"), 1: [_cmb("center"), _cmb("right")]},
        location_combo_map={0: [_cmb("北京"), _cmb("北京"), _cmb("东城区")]},
    )
    assert builder.get_results(host) == {0: [10, 0], 1: [[0, 5], [2, 0]]}
    assert builder.get_text_results(host) == {0: ["A"], 1: ["r1||c2"]}
    assert builder.get_location_results(host) == {0: ["北京", "北京", "东城区"]}
    assert builder.get_text_random_modes(host) == {0: "none", 1: "integer"}
    assert builder.get_text_random_int_ranges(host) == {1: [3, 7]}
    assert builder.get_multi_text_blank_modes(host) == {2: ["name", "integer", "none"]}
    assert builder.get_multi_text_blank_int_ranges(host) == {2: [[], [1, 9]]}
    assert builder.get_multi_text_blank_ai_flags(host) == {2: [True, False]}
    assert builder.get_ai_flags(host) == {0: True, 1: False}
    assert builder.get_attached_select_results(host)[0][0]["weights"] == [0, 4]
    assert builder.get_bias_presets(host) == {0: "left", 1: ["center", "right"]}
    assert builder.get_dimensions(host) == {0: "体验"}

    te, ee = PlainTextEdit(), PlainTextEdit()
    te.setPlainText("  custom  ")
    qtbot.addWidget(te)
    qtbot.addWidget(ee)
    opt_host = _Host(
        text_edit_map={0: [_line(""), _line("  ")]},
        option_fill_state_map={
            0: {
                0: {"ai_cb": _chk(True), "group": _rg(0), "edit": te},
                1: {"group": _rg(1)},
                2: {"group": _rg(2)},
                3: {"group": _rg(3)},
                4: {"group": _rg(4), "min_edit": _line("5"), "max_edit": _line("9")},
                5: {"group": _rg(0), "edit": te},
                6: {"group": _rg(0), "edit": ee},
            }
        },
    )
    assert builder.get_text_results(opt_host)[0] == ["无"]
    assert builder.get_option_fill_results(opt_host)[0] == [
        OPTION_FILL_AI_TOKEN,
        "__RANDOM_NAME__",
        "__RANDOM_MOBILE__",
        "__RANDOM_ID_CARD__",
        "__RANDOM_INT__:5:9",
        "custom",
        None,
    ]


@pytest.mark.parametrize(
    ("fn", "kw", "match"),
    [
        (builder.get_results, {"slider_map": {0: [_sl(0), _sl(-1)]}}, "选项配比不能全为0"),
        (
            builder.get_results,
            {"matrix_row_slider_map": {0: [[_sl(0), _sl(0)]]}},
            "第1行配比不能全为0",
        ),
        (
            builder.get_attached_select_results,
            {
                "attached_select_slider_map": {
                    0: [{"option_index": 2, "option_text": "", "sliders": [_sl(0)]}]
                }
            },
            "第3项",
        ),
    ],
)
def test_wizard_result_builder_rejects_zero_weight_groups(fn, kw: dict, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        fn(_Host(**kw))


def test_wizard_validation_random_integer_and_weights(qtbot) -> None:
    v_int, v_wt, v_acc = (
        validation.validate_random_integer_inputs,
        validation.validate_non_zero_weights,
        validation.validate_before_accept,
    )
    for fn, kw, err in (
        (
            v_int,
            {
                "text_random_mode_map": {0: "integer"},
                "text_random_int_min_edit_map": {0: _line("")},
                "text_random_int_max_edit_map": {0: _line("5")},
            },
            "随机整数范围未填写完整",
        ),
        (
            v_int,
            {
                "multi_text_blank_radio_groups": {0: [_rg(4)]},
                "multi_text_blank_integer_range_edits": {0: [(_line(""), _line(""))]},
            },
            "填空1随机整数范围未填写完整",
        ),
        (
            v_int,
            {
                "option_fill_state_map": {
                    0: {2: {"group": _rg(4), "min_edit": _line(""), "max_edit": _line("9")}}
                }
            },
            "第3个附加填空随机整数范围未填写完整",
        ),
        (v_wt, {"slider_map": {0: [_sl(0)]}}, "选项配比不能全为0"),
        (
            v_wt,
            {
                "entries": [QuestionEntry("multiple", [0, 0], question_num=1)],
                "slider_map": {0: [_sl(0), _sl(0)]},
            },
            "多选概率不能全为0",
        ),
        (v_wt, {"matrix_row_slider_map": {0: [[_sl(0)]]}}, "第1行"),
        (
            v_acc,
            {"attached_select_slider_map": {0: [{"option_text": "嵌入选项", "sliders": [_sl(0)]}]}},
            "嵌入选项",
        ),
    ):
        host = _Host(**kw)
        assert fn(host) is False and err in host.errors[-1][0]

    assert v_int(_Host(option_fill_state_map={0: {0: {"ai_cb": _chk(True), "group": _rg(4)}}}))
    assert v_acc(
        _Host(
            slider_map={0: [_sl(1)]},
            matrix_row_slider_map={1: [[_sl(0), _sl(2)]]},
            attached_select_slider_map={2: [{"sliders": [_sl(1)]}]},
        )
    )
