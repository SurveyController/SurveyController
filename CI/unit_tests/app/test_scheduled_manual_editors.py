from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog
from qfluentwidgets import CheckBox, ComboBox, LineEdit, RadioButton, StrongBodyLabel
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.scheduled_prefill import ScheduledPrefillMatchItem, ScheduledPrefillMatchReport
from software.ui.dialogs.scheduled_manual_completion_dialog import ScheduledManualCompletionDialog


def _dialog(qtbot, kind, *, rows=1, **fields):
    question = SurveyQuestionMeta(num=1, title="题目", type_code="1", **fields)
    entry = QuestionEntry(kind, None, question_num=1, rows=rows)
    item = ScheduledPrefillMatchItem(1, "题目", kind, False)
    dialog = ScheduledManualCompletionDialog(
        survey_title="问卷",
        questions_info=[question],
        entries=[entry],
        report=ScheduledPrefillMatchReport(1, 0, items=(item,)),
    )
    qtbot.addWidget(dialog)
    dialog.submit_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted
    return dialog


def _accepted(dialog):
    dialog.submit_btn.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    (entry,) = dialog.build_updated_entries()
    return entry


def test_enter_submits_valid_answers(qtbot):
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        dialog = _dialog(qtbot, "text")
        dialog.show()
        edit = dialog.findChild(LineEdit)
        qtbot.keyClick(edit, key)
        assert dialog.isVisible()
        edit.setText("答案")
        qtbot.keyClick(edit, key)
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.build_updated_entries()[0].texts == ["答案"]


def test_location_answer(qtbot):
    dialog = _dialog(qtbot, "text", is_location=True)
    dialog.findChild(LineEdit).setText("北京市/北京市/海淀区")
    assert _accepted(dialog).location_parts == ["北京市", "北京市", "海淀区"]


def test_manual_completion_uses_display_number_and_preserves_entry_id(qtbot):
    dialog = _dialog(qtbot, "text", display_num=14)
    assert dialog.findChild(StrongBodyLabel).text().startswith("第 14 题")
    assert dialog._collectors[0][1]() == (False, "第 14 题请填写文本答案")
    dialog.findChild(LineEdit).setText("测试员")
    assert _accepted(dialog).question_num == 1


def test_multi_text_answer(qtbot):
    dialog = _dialog(qtbot, "multi_text", text_input_labels=["姓", "名"])
    first, second = dialog.findChildren(LineEdit)
    first.setText("李")
    dialog.submit_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted
    second.setText("小明")
    entry = _accepted(dialog)
    assert entry.texts == ["李", "小明"]
    assert entry.multi_text_blank_ai_flags == [False, False]


def test_matrix_answer(qtbot):
    dialog = _dialog(qtbot, "matrix", rows=2, option_texts=["是", "否"])
    first, second = dialog.findChildren(ComboBox)
    first.setCurrentIndex(2)
    dialog.submit_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted
    second.setCurrentIndex(1)
    assert _accepted(dialog).custom_weights == [[0.0, 100.0], [100.0, 0.0]]


def test_long_choice_with_fill(qtbot):
    dialog = _dialog(qtbot, "dropdown", options=9, fillable_options=[8])
    dialog.findChild(ComboBox).setCurrentIndex(9)
    dialog.findChild(LineEdit).setText("补充")
    entry = _accepted(dialog)
    assert entry.option_fill_texts == [""] * 8 + ["补充"]
    assert entry.custom_weights == [0.0] * 8 + [100.0]


def test_radio_with_fill(qtbot):
    dialog = _dialog(qtbot, "single", options=2, fillable_options=[0])
    dialog.findChildren(RadioButton)[0].setChecked(True)
    dialog.findChild(LineEdit).setText("补充")
    assert _accepted(dialog).option_fill_texts == ["补充", ""]


def test_multiple_limits_and_fill(qtbot):
    dialog = _dialog(
        qtbot, "multiple", options=3, fillable_options=[0, 1], multi_min_limit=2, multi_max_limit=2
    )
    choices = [
        cb for cb in dialog.findChildren(CheckBox) if cb is not dialog.skip_duration_checkbox
    ]
    for cb in choices:
        cb.setChecked(True)
    dialog.submit_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted
    choices[1].setChecked(False)
    first, second = dialog.findChildren(LineEdit)
    first.setText("补充")
    second.setText("未选择")
    entry = _accepted(dialog)
    assert entry.option_fill_texts == ["补充", "", ""]
    assert entry.custom_weights == [100.0, 0.0, 100.0]
