import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import make_workbench_presenter
from software.app.config import SHORTCUTS_SETTING_KEY, app_settings


@pytest.fixture
def page(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SURVEYCONTROLLER_QSETTINGS_FILE", str(tmp_path / "settings.ini"))
    app_settings().setValue(SHORTCUTS_SETTING_KEY, True)
    presenter, _, host = make_workbench_presenter(monkeypatch, qtbot)
    page = presenter.dashboard
    host.resize(1200, 800)
    page.resize(host.size())
    host.show()
    qtbot.waitUntil(page.url_edit.hasFocus, timeout=1500)
    return page


def test_url_enter_and_switch(page, qtbot):
    page.parse_btn.clicked.disconnect()
    calls = []
    page.parse_btn.clicked.connect(lambda: calls.append(True))
    page.url_edit.setText("https://example.org")
    qtbot.keyClick(page.url_edit, Qt.Key.Key_Return)
    assert calls == [True]
    app_settings().setValue(SHORTCUTS_SETTING_KEY, False)
    qtbot.keyClick(page.url_edit, Qt.Key.Key_Return)
    assert calls == [True]


def test_scheduled_navigation(page, qtbot):
    panel = page.scheduled_prefill_panel
    panel.set_rules([{"keyword": str(i), "answer": "A"} for i in range(2)])
    page.open_scheduled_prefill_step()
    table = panel.rules_table
    qtbot.waitUntil(table.hasFocus)
    qtbot.keyClick(table, Qt.Key.Key_Down)
    assert table.currentRow() == 1
    qtbot.keyClick(table, Qt.Key.Key_F2)
    editor = page.focusWidget()
    assert isinstance(editor, QLineEdit)
    editor.setText("更新")
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(table.hasFocus)
    assert table.item(1, 0).text() == "更新"
    assert page.current_step() == "questions"
    panel.startRequested.disconnect()
    with qtbot.waitSignal(panel.startRequested):
        qtbot.keyClick(table, Qt.Key.Key_Return)
    qtbot.keyClick(table, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(page.url_edit.hasFocus)


def test_question_navigation(page, qtbot):
    info = [SurveyQuestionMeta(num=i, title=str(i), type_code="1") for i in (1, 2)]
    entries = [QuestionEntry("text", None, question_num=i, texts=["A"]) for i in (1, 2)]
    page.workbench_state.set_questions(info, entries)
    page.open_inline_question_wizard(entries, info)
    wizard = page._inline_wizard
    tree = wizard._tree_widget
    qtbot.waitUntil(tree.hasFocus)
    qtbot.keyClick(tree, Qt.Key.Key_Down)
    assert wizard._current_question_idx == 1
    qtbot.keyClick(tree, Qt.Key.Key_Return)
    qtbot.waitUntil(page.strategy_next_btn.hasFocus)
    qtbot.keyClick(page.strategy_next_btn, Qt.Key.Key_Return)
    panel = page.run_setup_panel
    qtbot.waitUntil(panel.target_spin.hasFocus)
    qtbot.keyClick(panel.target_spin, Qt.Key.Key_Return)
    panel.start_btn.setEnabled(True)
    panel.start_btn.setFocus()
    with qtbot.assertNotEmitted(panel.start_btn.clicked):
        qtbot.keyClick(panel.start_btn, Qt.Key.Key_Return)
    panel.target_spin.setFocus()
    assert page.current_step() == "run_setup"
    qtbot.keyClick(panel.target_spin, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(page.strategy_next_btn.hasFocus)
