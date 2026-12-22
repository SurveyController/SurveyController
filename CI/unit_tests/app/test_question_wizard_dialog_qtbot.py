from __future__ import annotations

from concurrent.futures import Future

import pytest
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QImageWriter, QIntValidator
from PySide6.QtWidgets import QGraphicsOpacityEffect, QTreeWidgetItem
from qfluentwidgets import BodyLabel, CheckBox, InfoBadge, LineEdit
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.default_builder import build_default_question_entries
from surveycore.providers.contracts import LOGIC_PARSE_STATUS_COMPLETE, SurveyQuestionMeta

from software.app.config import DEFAULT_FILL_TEXT
from software.ui.pages.workbench.question_editor.fill_mode_selector import FillModeSelector
from software.ui.pages.workbench.question_editor.question_media_preview import (
    QuestionMediaThumbnail,
)
from software.ui.pages.workbench.question_editor.wizard_dialog import (
    QuestionWizardDialog,
    QuestionWizardPanel,
)


def _entries() -> list[QuestionEntry]:
    return [
        QuestionEntry(
            "single",
            [1, 1],
            option_count=2,
            distribution_mode="custom",
            custom_weights=[50, 50],
            question_num=1,
        ),
        QuestionEntry("text", [1], texts=["默认值"], option_count=1, question_num=2),
    ]


def _meta(num: int, title: str, **kwargs) -> SurveyQuestionMeta:
    return SurveyQuestionMeta(
        num=num, title=title, page=1, logic_parse_status=LOGIC_PARSE_STATUS_COMPLETE, **kwargs
    )


def _open_dialog(qtbot, entries, info, wait_pred=None) -> QuestionWizardDialog:
    dlg = QuestionWizardDialog(entries, info, "demo")
    qtbot.addWidget(dlg)
    dlg.show()
    if wait_pred is not None:
        qtbot.waitUntil(lambda: bool(wait_pred(dlg)))
    return dlg


def _set_mode(selector: FillModeSelector, mode: str) -> None:
    selector.combo.setCurrentIndex(selector.combo.findData(mode))


def test_question_wizard_dialog_logic_view_numbering_and_search(qtbot) -> None:
    info = [
        _meta(
            1,
            "第一题",
            display_num=1,
            option_texts=["显示下一题", "苹果"],
            has_dependent_display_logic=True,
            controls_display_targets=[{"condition_option_indices": [0], "target_question_num": 2}],
        ),
        _meta(
            2,
            "第二题",
            display_num=1,
            option_texts=["西瓜"],
            has_display_condition=True,
            display_conditions=[{"condition_question_num": 1, "condition_option_indices": [0]}],
        ),
    ]
    dlg = _open_dialog(qtbot, _entries(), info, lambda d: d._tree_widget.topLevelItemCount())
    assert dlg._current_view_mode == "logic"

    tree = dlg._tree_widget
    assert tree is not None
    page_item = tree.topLevelItem(0)
    assert page_item is not None
    first, second = page_item.child(0), page_item.child(1)
    assert first is not None and second is not None
    for item, label in ((first, "1."), (second, "1.")):
        row = tree.itemWidget(item, 0)
        assert row is not None
        assert next(lb.text() for lb in row.findChildren(BodyLabel)) == label

    dlg._on_tree_item_clicked(second, 0)
    assert dlg._current_question_idx == 1
    rel = first.child(0)
    assert isinstance(rel, QTreeWidgetItem) and first.isExpanded()
    dlg._on_tree_item_clicked(rel, 0)
    assert dlg._current_question_idx == 1

    qtbot.waitUntil(lambda: dlg._search_edit is not None and dlg._search_edit.isVisible())
    assert dlg._search_edit is not None
    dlg._search_edit.setText("苹果")
    qtbot.waitUntil(lambda: dlg._search_popup is not None and dlg._search_popup.isVisible())
    assert dlg._search_popup is not None and dlg._search_popup.count() == 1
    result = dlg._search_popup.item(0)
    assert result is not None and "第一题" in result.text()


def test_wjx_visible_numbers_in_tree_details_and_search_keep_internal_ids(qtbot) -> None:
    info = [
        _meta(
            13,
            "请选择",
            display_num=11,
            type_code="7",
            options=2,
            option_texts=["总部‐研发部", "总部‐测试部"],
            provider_type="multilevel_dropdown",
            provider_question_id="13",
            provider_page_raw={"submit_values": ["总部‐研发部", "总部‐测试部"]},
        ),
        _meta(
            14,
            "姓名，年龄，电话",
            display_num=12,
            type_code="9",
            text_inputs=3,
            text_input_labels=["姓名", "年龄", "电话"],
            is_multi_text=True,
            provider_question_id="14",
        ),
        _meta(
            15, "简答题", display_num=13, type_code="2", text_inputs=1, provider_question_id="15"
        ),
        _meta(
            16,
            "您的姓名",
            display_num=14,
            type_code="1",
            text_inputs=1,
            text_input_labels=["姓名"],
            provider_question_id="16",
        ),
    ]
    entries = build_default_question_entries(info)
    dlg = _open_dialog(qtbot, entries, info, lambda d: d._tree_widget.topLevelItemCount())
    tree = dlg._tree_widget
    assert tree is not None
    page = tree.topLevelItem(0)
    assert page is not None and page.childCount() == 4
    for index, expected in enumerate((11, 12, 13, 14)):
        item = page.child(index)
        assert item is not None
        row = tree.itemWidget(item, 0)
        assert row is not None
        assert next(label.text() for label in row.findChildren(BodyLabel)) == f"{expected}."
        assert dlg._format_question_label(index) == f"第{expected}题"
        assert dlg._build_search_result_item(index, "").text().startswith(f"第{expected}题 ")
        dlg._on_tree_item_clicked(item, 0)
        assert dlg._current_question_idx == index
    assert [entry.question_type for entry in dlg.entries] == [
        "dropdown",
        "multi_text",
        "text",
        "text",
    ]
    assert [entry.question_num for entry in dlg.entries] == [13, 14, 15, 16]
    assert [entry.provider_question_id for entry in dlg.entries] == ["13", "14", "15", "16"]


@pytest.mark.parametrize(
    ("text", "press_return", "expected", "expected_ratio"),
    [("79", True, 50, "61.7%"), ("79", False, 50, "61.7%"), ("", False, 7, "18.4%")],
)
def test_question_wizard_panel_syncs_weight_after_edit(
    qtbot, text: str, press_return: bool, expected: int, expected_ratio: str
) -> None:
    entry = _entries()[0]
    entry.option_count, entry.custom_weights = 3, [7.0, 6.0, 25.0]
    panel = QuestionWizardPanel(
        [entry], [SurveyQuestionMeta(num=1, title="第一题", option_texts=["A", "B", "C"])]
    )
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    qtbot.waitUntil(lambda: 0 in panel.slider_map)
    first, second, _ = [
        e for e in panel.findChildren(LineEdit) if isinstance(e.validator(), QIntValidator)
    ]
    preview = next(lb for lb in panel.findChildren(BodyLabel) if "预计占比" in lb.text())

    qtbot.mouseClick(first, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(first.hasFocus)
    first.selectAll()
    qtbot.keyClick(first, Qt.Key.Key_Backspace)
    if text:
        qtbot.keyClicks(first, text)
    assert first.text() == text
    if press_return:
        qtbot.keyClick(first, Qt.Key.Key_Return)
    else:
        qtbot.mouseClick(second, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(second.hasFocus)
    assert first.text() == str(expected) and panel.slider_map[0][0].value() == expected
    assert expected_ratio in preview.text()


def test_question_wizard_dialog_validation_error_and_media_thumbnail(qtbot) -> None:
    dlg = QuestionWizardDialog(
        [QuestionEntry("text", [1], texts=["默认答案"], option_count=1, question_num=1)],
        [_meta(1, "随机整数测试")],
        "demo",
    )
    qtbot.addWidget(dlg)
    dlg.text_random_mode_map[0] = "integer"
    dlg.show()
    dlg.accept()
    qtbot.waitUntil(lambda: dlg._validation_error_dialog is not None)
    assert dlg._validation_error_dialog is not None and dlg._current_question_idx == 0

    item = {"source_url": "https://example.com/a.png", "label": "题干图"}
    pending: Future[bytes] = Future()
    w1 = QuestionMediaThumbnail(item, media_fetcher=lambda _u: pending)
    qtbot.addWidget(w1)
    w1.show()
    w1.deleteLater()
    qtbot.wait(10)
    assert pending.cancelled()

    future, calls = Future(), []
    w2 = QuestionMediaThumbnail(item, media_fetcher=lambda url: calls.append(url) or future)
    qtbot.addWidget(w2)
    assert w2.image_label.text() == "图片"
    image = QImage(2, 2, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.red)
    buf = QBuffer()
    assert buf.open(QIODevice.OpenModeFlag.WriteOnly) and QImageWriter(buf, b"PNG").write(image)
    future.set_result(buf.data().data())
    qtbot.waitUntil(lambda: w2.image_label.text() == "")
    assert calls == ["https://example.com/a.png"] and w2.image_label.text() == ""


def test_question_wizard_dialog_text_and_multi_text_fill_modes(qtbot) -> None:
    dlg = _open_dialog(
        qtbot,
        [QuestionEntry("text", [1], texts=["默认答案"], option_count=1, question_num=1)],
        [_meta(1, "填空题")],
        lambda d: d._entry_card_widgets,
    )
    card = dlg._entry_card_widgets[0]
    sel = card.findChild(FillModeSelector)
    assert sel is not None and sel.current_mode() == "none"
    assert dlg.text_container_map[0].isVisibleTo(card) and not sel.range_widget.isVisibleTo(card)

    assert sel.combo.findData("ai") == -1
    dlg.ai_check_map[0].click()
    assert sel.current_mode() == "ai" and not dlg.text_container_map[0].isVisibleTo(card)
    assert not sel.range_widget.isVisibleTo(card) and dlg.get_ai_flags()[0] is True
    assert dlg.get_text_random_modes()[0] == "none"

    dlg.ai_check_map[0].click()
    _set_mode(sel, "integer")
    assert sel.current_mode() == "integer" and not dlg.text_container_map[0].isVisibleTo(card)
    assert sel.range_widget.isVisibleTo(card)
    sel.min_edit.setText("5")
    sel.max_edit.setText("15")
    assert dlg.get_ai_flags()[0] is False and dlg.get_text_random_modes()[0] == "integer"
    assert dlg.get_text_random_int_ranges()[0] == [5, 15]

    mdlg = _open_dialog(
        qtbot,
        [QuestionEntry("multi_text", [1], texts=["甲||乙"], option_count=1, question_num=1)],
        [_meta(1, "多项填空", text_inputs=2, is_multi_text=True)],
        lambda d: d._entry_card_widgets,
    )
    edits = mdlg.text_edit_map[0][0]
    assert isinstance(edits, list)
    for edit in edits:
        edit.setText("")
    assert mdlg.get_text_results()[0] == [DEFAULT_FILL_TEXT]

    mcard = mdlg._entry_card_widgets[0]
    sels = mcard.findChildren(FillModeSelector)
    assert len(sels) == 2
    _set_mode(sels[1], "integer")
    sels[1].min_edit.setText("1")
    sels[1].max_edit.setText("9")
    assert mdlg.text_container_map[0].isVisibleTo(mcard) and sels[1].range_widget.isVisibleTo(mcard)
    assert edits[0].isEnabled() and not edits[1].isEnabled()
    assert mdlg.get_multi_text_blank_modes()[0] == ["none", "integer"]
    assert mdlg.get_multi_text_blank_int_ranges()[0] == [[], [1, 9]]

    mdlg.ai_check_map[0].click()
    assert mdlg.get_ai_flags()[0]
    assert not mdlg.text_container_map[0].isVisibleTo(mcard)
    assert mdlg.get_multi_text_blank_ai_flags()[0] == [True, True]
    mdlg.ai_check_map[0].click()
    assert mdlg.get_multi_text_blank_ai_flags()[0] == [False, False]
    assert mdlg.get_multi_text_blank_modes()[0] == ["none", "integer"]


def test_question_wizard_dialog_option_fill_mode_selector_updates_fill_result(qtbot) -> None:
    entry = QuestionEntry(
        "single",
        [1, 1],
        option_count=2,
        distribution_mode="custom",
        custom_weights=[50, 50],
        question_num=1,
        fillable_option_indices=[0],
        option_fill_texts=[["无", "不便说明\n谢谢"], None],
    )
    info = [_meta(1, "带填空单选", options=2, option_texts=["其他", "B"], fillable_options=[0])]
    dlg = _open_dialog(qtbot, [entry], info, lambda d: d._entry_card_widgets)
    card = dlg._entry_card_widgets[0]
    assert "附带填空" in [w.text() for w in card.findChildren(InfoBadge)]
    sel = card.findChild(FillModeSelector)
    assert sel is not None
    edits, st = dlg.option_fill_edit_map[0][0], dlg.option_fill_state_map[0][0]
    add_btn, rows_box, sym_edit = st["add_btn"], st["rows_container"], st["symbolic_edit"]

    assert add_btn.isVisibleTo(card) and rows_box.isVisibleTo(card)
    assert not sym_edit.isVisibleTo(card) and not sel.range_widget.isVisibleTo(card)
    assert len(edits) == 2 and edits[0].text() == "无"
    assert dlg.get_option_fill_results()[0] == [["无", "不便说明\n谢谢"], None]

    add_btn.click()
    assert len(edits) == 3
    for e, v in zip(edits, ("意见一", " ", " 意见二 "), strict=True):
        e.setText(v)
    assert dlg.get_option_fill_results()[0] == [["意见一", "意见二"], None]

    for mode, placeholder, token in (
        ("ai", "AI 生成", "__AI_FILL__"),
        ("name", "随机姓名", "__RANDOM_NAME__"),
    ):
        _set_mode(sel, mode)
        assert not add_btn.isVisibleTo(card) and not rows_box.isVisibleTo(card)
        assert sym_edit.isVisibleTo(card) and not sym_edit.isEnabled()
        assert sym_edit.placeholderText() == placeholder
        assert dlg.get_option_fill_results()[0] == [token, None]

    _set_mode(sel, "integer")
    assert (
        not sym_edit.isVisibleTo(card)
        and not rows_box.isVisibleTo(card)
        and sel.range_widget.isVisibleTo(card)
    )
    sel.min_edit.setText("10")
    sel.max_edit.setText("20")
    assert dlg.get_option_fill_results()[0] == ["__RANDOM_INT__:10:20", None]


def test_wizard_retains_ai_switch_for_choice(qtbot) -> None:
    entries = _entries()[:1]
    entries[0].ai_enabled = True
    dlg = _open_dialog(
        qtbot,
        entries,
        [_meta(1, "选择", option_texts=["甲", "乙"])],
        lambda dialog: 0 in dialog.ai_check_map,
    )
    assert dlg.get_ai_flags() == {0: True}
    check = dlg.ai_check_map[0]
    assert isinstance(check, CheckBox)
    slider = dlg.slider_map[0][0]
    controls = slider.parentWidget()
    assert controls is not None
    edit = controls.findChild(LineEdit)
    assert edit is not None
    original = slider.value()
    assert not slider.isEnabled() and not edit.isEnabled()
    effect = controls.graphicsEffect()
    assert isinstance(effect, QGraphicsOpacityEffect)
    assert effect.opacity() == pytest.approx(0.4)
    check.click()
    assert dlg.get_ai_flags() == {0: False}
    assert slider.isEnabled() and edit.isEnabled()
    effect = controls.graphicsEffect()
    assert isinstance(effect, QGraphicsOpacityEffect)
    assert effect.opacity() == 1
    slider.setValue(original - 1)
    check.click()
    qtbot.keyClick(slider, Qt.Key.Key_Right)
    assert slider.value() == original - 1
    check.click()
    assert slider.value() == original - 1


def test_multi_text_ai_reopens_saved_modes(qtbot):
    for flags in ([True, True], [True, False]):
        entry = QuestionEntry(
            "multi_text", [1], texts=["甲||乙"], question_num=1, multi_text_blank_ai_flags=flags
        )
        dlg = _open_dialog(
            qtbot,
            [entry],
            [_meta(1, "多项填空", text_inputs=2, is_multi_text=True)],
            lambda d: d._entry_card_widgets,
        )
        assert dlg.get_ai_flags()[0] == all(flags)
        assert dlg.get_multi_text_blank_ai_flags()[0] == flags
        dlg.ai_check_map[0].click()
        assert dlg.get_multi_text_blank_ai_flags()[0] == [not all(flags)] * 2


def test_matrix_ai_locks_all_rows(qtbot):
    entry = QuestionEntry("matrix", [[1, 2], [2, 1]], rows=2, option_count=2, question_num=1)
    dlg = _open_dialog(
        qtbot, [entry], [_meta(1, "矩阵", rows=2, options=2)], lambda d: d.matrix_row_slider_map
    )
    sliders = [slider for row in dlg.matrix_row_slider_map[0] for slider in row]
    assert len(sliders) == 4
    presets = dlg.bias_preset_map[0]
    assert isinstance(presets, list) and presets
    for enabled in (False, True):
        dlg.ai_check_map[0].click()
        assert all(slider.isEnabled() == enabled for slider in sliders)
        assert all(preset.isEnabled() == enabled for preset in presets)
