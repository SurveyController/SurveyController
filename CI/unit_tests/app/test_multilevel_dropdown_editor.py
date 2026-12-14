from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QWidget
from qfluentwidgets import Slider
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.config.codec import deserialize_question_entry, serialize_question_entry
from software.ui.pages.workbench.question_editor.multilevel_editor import MultilevelDropdownEditor
from software.ui.pages.workbench.question_editor.multilevel_paths import MultilevelPaths
from software.ui.pages.workbench.question_editor.wizard_dialog import QuestionWizardDialog

SEPARATOR = chr(0x2010)
PATHS = [
    ("湖南省", "长沙市", "岳麓区", "湖南大学"),
    ("湖南省", "长沙市", "岳麓区", "中南大学"),
    ("湖南省", "株洲市", "天元区"),
    ("广东省", "深圳市", "南山区", "深圳大学"),
]


def _click(qtbot, widget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)


def _editor(qtbot, weights=None):
    weights = [1.0] * len(PATHS) if weights is None else weights
    entry = QuestionEntry(
        "multilevel_dropdown", weights, option_count=len(PATHS), custom_weights=weights
    )
    editor = MultilevelDropdownEditor(entry, [SEPARATOR.join(p) for p in PATHS])
    qtbot.addWidget(editor)
    editor.resize(780, 520)
    editor.show()
    return editor


def test_selection_groups_and_empty_custom_weights(qtbot):
    paths = MultilevelPaths([SEPARATOR.join(p) for p in PATHS], [2.5, 7.5, 0, 30])
    paths.select([3], False)
    assert paths.values == [2.5, 7.5, 0, 0]
    paths.select([2], True)
    assert paths.values == [2.5, 7.5, 1, 0]

    texts = [SEPARATOR.join(p) for p in [("省-A", "市"), ("省-A", "市", "校"), ("省-B", "市")]]
    ed = MultilevelDropdownEditor(
        QuestionEntry("multilevel_dropdown", [1, 0, 0, 2], option_count=4), [*texts, texts[0]]
    )
    qtbot.addWidget(ed)
    assert ed.paths.parts == [("省-A", "市"), ("省-A", "市", "校"), ("省-B", "市"), ("省-A", "市")]
    assert list(ed.distribution.group_cards) == [("省-A",), ("省-A", "市"), ("省-B",)]
    ed.distribution.sliders[3].setValue(400)
    assert ed.get_weights() == [1, 0, 0, 4]

    ed2 = MultilevelDropdownEditor(
        QuestionEntry("multilevel_dropdown", [0, 2.5], option_count=2, custom_weights=[]),
        ["甲省", "乙省"],
    )
    qtbot.addWidget(ed2)
    assert ed2.get_weights() == [0, 2.5]


def test_search_and_group_selection_keep_hidden_choices(qtbot):
    editor = _editor(qtbot, [0, 0, 0, 1])
    dist = editor.distribution
    editor.search_edit.setText("长沙市")
    _click(qtbot, editor.select_button)
    assert editor.get_weights() == [1, 1, 0, 1] and set(dist.sliders) == {0, 1}
    editor.search_edit.clear()
    editor._filter()
    assert len(dist.sliders) == 4

    group_cb, prov_cb = dist.group_checks[PATHS[0][:-1]], dist.group_checks[("湖南省",)]
    for widget, expected in (
        (dist.option_checks[0], [0, 1, 0, 1]),
        (group_cb, [1, 1, 0, 1]),
        (group_cb, [0, 0, 0, 1]),
        (prov_cb, [1, 1, 1, 1]),
        (group_cb, [0, 0, 1, 1]),
        (prov_cb, [1, 1, 1, 1]),
        (prov_cb, [0, 0, 0, 1]),
    ):
        if widget is group_cb and expected == [1, 1, 0, 1]:
            assert group_cb.checkState() == Qt.CheckState.PartiallyChecked
        if widget is prov_cb and expected == [1, 1, 1, 1] and editor.get_weights() == [0, 0, 1, 1]:
            assert prov_cb.checkState() == Qt.CheckState.PartiallyChecked
        _click(qtbot, widget)
        assert editor.get_weights() == expected

    editor.only_selected.setChecked(True)
    assert set(dist.sliders) == {3}
    assert list(dist.group_cards) == [
        ("广东省",),
        ("广东省", "深圳市"),
        ("广东省", "深圳市", "南山区"),
    ]


def test_grouped_sliders_update_global_ratios_and_reject_zero_weights(qtbot):
    editor = _editor(qtbot)
    dist = editor.distribution
    dist.sliders[0].setValue(300)
    assert editor.get_weights() == [3, 1, 1, 1]
    assert [lb.text() for lb in dist.ratio_labels.values()] == ["50.0%", "16.7%", "16.7%", "16.7%"]
    for slider in dist.sliders.values():
        slider.setValue(0)
    assert editor.paths.selected == {0, 1, 2, 3}
    with pytest.raises(ValueError, match="权重"):
        editor.get_weights()
    assert editor.error_bar.isVisible()
    dist.sliders[1].setValue(100)
    assert editor.get_weights() == [0, 1, 0, 0] and dist.ratio_labels[1].text() == "100.0%"
    editor._clear()
    assert editor.validation_message() == "请选择至少一条路径"
    assert all(not cb.isChecked() for cb in dist.option_checks.values())


def test_slider_sync_wizard_roundtrip_and_only_selected_filter(qtbot):
    entry = QuestionEntry("multilevel_dropdown", [1, 1], option_count=2, question_num=1)
    dialog = QuestionWizardDialog(
        [entry], [SurveyQuestionMeta(num=1, title="地区", option_texts=["甲省", "乙省"])]
    )
    qtbot.addWidget(dialog)
    dialog.show()
    ed0 = dialog.multilevel_map[0]
    first, second = ed0.distribution.sliders[0], ed0.distribution.sliders[1]
    assert type(first) is Slider
    first.setValue(300)
    first.setFocus()
    qtbot.keyClick(first, Qt.Key.Key_Right)
    assert ed0.paths.values == [3.01, 1]
    second.setValue(500)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted and dialog.get_results()[0] == [3.01, 5]

    weights = [0.125, 0.375, 0, 12345.6789]
    editor = _editor(qtbot, weights)
    dist = editor.distribution
    assert dist.sliders[3].value() == dist.sliders[3].maximum() and editor.get_weights() == weights
    dist.sliders[0].setValue(5000)
    assert editor.get_weights() == [12345.6789 / 2, 0.375, 0, 12345.6789]

    ed2 = _editor(qtbot, [0, 2, 0, 3])
    d2 = ed2.distribution
    assert set(d2.sliders) == {0, 1, 2, 3}
    d2.sliders[0].setValue(500)
    assert ed2.get_weights() == [5, 2, 0, 3] and d2.option_checks[0].isChecked()
    ed2.only_selected.setChecked(True)
    assert set(d2.sliders) == {0, 1, 3}
    _click(qtbot, d2.group_checks[PATHS[0][:-1]])
    assert ed2.get_weights() == [0, 0, 0, 3] and set(d2.sliders) == {3}

    w2 = [0, 2.5, 7.5, 30]
    e2 = QuestionEntry(
        "multilevel_dropdown", w2, option_count=4, custom_weights=list(w2), question_num=1
    )
    info = [
        SurveyQuestionMeta(num=1, title="地区", option_texts=[SEPARATOR.join(p) for p in PATHS])
    ]
    dlg = QuestionWizardDialog([e2], info)
    qtbot.addWidget(dlg)
    assert dlg.get_results()[0] == w2
    dlg.multilevel_map[0]._clear()
    dlg.reject()
    assert e2.custom_weights == w2
    dlg2 = QuestionWizardDialog([e2], info)
    qtbot.addWidget(dlg2)
    dlg2.accept()
    assert dlg2.result() == QDialog.DialogCode.Accepted
    weights = dlg2.get_results()[0]
    assert weights == w2
    assert all(isinstance(weight, (float, int)) for weight in weights)
    e2.custom_weights = e2.probabilities = [
        float(w) for w in weights if isinstance(w, (float, int))
    ]
    assert deserialize_question_entry(serialize_question_entry(e2)).custom_weights == w2


def test_large_selection_pages_sliders_and_preserves_offscreen_edits(qtbot):
    count = 8000
    editor = MultilevelDropdownEditor(
        QuestionEntry("multilevel_dropdown", -1, option_count=count),
        [SEPARATOR.join((f"省{i // 1000}", f"市{i // 50}", f"学校{i}")) for i in range(count)],
    )
    qtbot.addWidget(editor)
    editor.resize(900, 700)
    editor.show()
    dist = editor.distribution
    assert len(dist.sliders) == 60 and len(editor.findChildren(QWidget)) < 500
    dist.sliders[0].setValue(300)
    _click(qtbot, dist.next_button)
    assert 0 not in dist.sliders
    dist.sliders[60].setValue(500)
    editor.search_edit.setText("学校7999")
    editor._filter()
    assert set(dist.sliders) == {7999}
    dist.sliders[7999].setValue(700)
    editor.search_edit.clear()
    editor._filter()
    assert dist.sliders[0].value() == 300
    w = editor.get_weights()
    assert (w[0], w[60], w[-1]) == (3, 5, 7)
    editor.paths.select(list(range(50, count)), False)
    editor.only_selected.setChecked(True)
    assert (
        not dist.pager.isVisible() and len(dist.sliders) == 50 and sum(editor.get_weights()) == 52
    )
