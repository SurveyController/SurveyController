from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from PySide6.QtWidgets import QLabel, QPushButton
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_STATUS_BLOCKED,
    REVERSE_FILL_STATUS_FALLBACK,
    ReverseFillIssue,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import FakeWorkbenchController, make_rf_plan, make_rf_spec
from software.ui.pages.workbench.reverse_fill.page import ReverseFillPage

if TYPE_CHECKING:
    from software.ui.controller.run_controller import RunController


def _ready_page(qtbot) -> ReverseFillPage:
    page = ReverseFillPage(cast("RunController", FakeWorkbenchController()))
    qtbot.addWidget(page)
    page.show()
    page._run_coordinator = SimpleNamespace(has_question_entries=lambda: True)
    page.url_edit.setText("https://www.wjx.cn/vm/demo.aspx")
    page.set_question_context(
        [
            SurveyQuestionMeta(num=1, title="性别", type_code="3", option_texts=["男", "女"]),
            SurveyQuestionMeta(num=2, title="建议", type_code="1"),
        ],
        [
            QuestionEntry("single", [1, 1], question_num=1),
            QuestionEntry("text", None, question_num=2),
        ],
        survey_title="满意度调查",
        survey_provider="wjx",
    )
    return page


def test_reverse_fill_preview_displays_visible_number_with_internal_plan_id(qtbot) -> None:
    page = _ready_page(qtbot)
    page.set_question_context(
        [SurveyQuestionMeta(num=15, display_num=13, title="简答题", type_code="2")],
        [QuestionEntry("text", None, question_num=15)],
        survey_title="测试",
        survey_provider="wjx",
    )
    spec = make_rf_spec(question_plans=[make_rf_plan(15, "简答题", "text")])
    page._on_preview_ready(page._preview_generation, spec, "", False)
    (item,) = page.workspace_panel._plan_items
    assert item.question_label == "第 13 题 简答题"
    assert item.question_num == 15


def test_reverse_fill_step_navigation_and_continue_button(qtbot) -> None:
    page = _ready_page(qtbot)
    assert page.main_stack.currentWidget() is page.entry_panel
    assert not page.entry_panel.continue_btn.isHidden()
    assert "满意度调查" in page.entry_panel.continue_btn.text()

    page.entry_panel.continue_btn.click()
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)
    assert page.workspace_panel.body_stack.currentWidget() is page.workspace_panel.empty_view

    url = "https://www.wjx.cn/vm/other.aspx"
    page.url_edit.setText(url)
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.entry_panel)
    assert page.entry_panel.continue_btn.isHidden()

    page.parse_btn.click()
    assert cast(FakeWorkbenchController, page.controller).parse_calls == [url]
    page.present_parse_succeeded(
        [SurveyQuestionMeta(num=1, title="性别", type_code="3", option_texts=["男", "女"])],
        "满意度调查",
    )
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)


def test_reverse_fill_workspace_states_filtering_blocking_and_running(qtbot, tmp_path) -> None:
    page = _ready_page(qtbot)
    xlsx = tmp_path / "sample.xlsx"
    xlsx.write_text("placeholder", encoding="utf-8")
    page._source_path = str(xlsx)
    page.open_workspace_step()
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)

    ws = page.workspace_panel
    page._preview_in_flight = True
    ws.show_loading_state(str(xlsx))
    assert ws.body_stack.currentWidget() is ws.loading_view
    assert ws.loading_ring.property("surveycontroller_active") is True
    ws.update_loading_progress("samples", 3, 6)
    assert not ws.loading_progress_bar.isHidden() and ws.loading_progress_bar.value() == 50

    spec = make_rf_spec(
        str(xlsx),
        samples=10,
        detected_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        question_plans=[
            make_rf_plan(1, "性别", "single", column_headers=["1、性别"]),
            make_rf_plan(
                2, "建议", "text", status=REVERSE_FILL_STATUS_FALLBACK, fallback_ready=True
            ),
        ],
        issues=[
            ReverseFillIssue(
                2, "建议", "warn", "mapping_missing", "未找到对应列", "将按常规配置填写"
            )
        ],
    )
    page._preview_in_flight = False
    page._on_preview_ready(page._preview_generation, spec, "", False)
    assert ws.loading_ring.property("surveycontroller_active") is False
    assert ws.body_stack.currentWidget() is ws.result_scroll
    assert ws.hero_metric_label.text() == "10 份" and page.start_btn.isEnabled()
    assert not ws.open_wizard_btn.isHidden() and not ws.filter_segmented.isHidden()
    assert ws.mapping_table.rowCount() == 2

    ws.filter_segmented.setCurrentItem("issues")
    assert ws.mapping_table.rowCount() == 1
    ws.filter_segmented.setCurrentItem("all")
    assert ws.mapping_table.rowCount() == 2

    changes: list[dict] = []
    page.configurationChanged.connect(changes.append)
    ws.format_combo.setCurrentIndex(1)
    ws.start_row_spin.setValue(2)
    assert (
        any("reverse_fill_format" in c for c in changes)
        and {"reverse_fill_start_row": 2} in changes
    )
    assert all(
        "·" not in w.text() for w in (*page.findChildren(QLabel), *page.findChildren(QPushButton))
    )

    blocked = make_rf_spec(
        str(xlsx),
        samples=5,
        question_plans=[make_rf_plan(1, "性别", "single", status=REVERSE_FILL_STATUS_BLOCKED)],
        issues=[
            ReverseFillIssue(1, "性别", "block", "mapping_missing", "未找到对应列", "请先处理")
        ],
    )
    page._on_preview_ready(page._preview_generation, blocked, "", False)
    assert not page.start_btn.isEnabled() and not ws.error_detail_label.isHidden()

    ok = make_rf_spec(
        str(xlsx),
        samples=5,
        question_plans=[make_rf_plan(1, "性别", "single", column_headers=["1、性别"])],
    )
    page._on_preview_ready(page._preview_generation, ok, "", False)
    assert page.start_btn.isEnabled()

    page.on_run_state_changed(True)
    assert not page.start_btn.isEnabled() and page.start_btn.text() == "执行中..."
    assert not ws.options_card.isEnabled()

    page.update_status("运行中", 5, 5)
    page.on_run_state_changed(False)
    assert page.start_btn.isEnabled() and page.start_btn.text() == "下一步"
    assert ws.options_card.isEnabled()

    page._on_preview_ready(page._preview_generation, None, "文件损坏", False)
    assert ws.hero_metric_label.text() == "无法导入" and not ws.retry_file_btn.isHidden()
    assert not page.start_btn.isEnabled()


def test_reverse_fill_mapping_table_preserves_detail_column_and_wraps_long_text(
    qtbot, tmp_path
) -> None:
    from PySide6.QtCore import Qt

    page = _ready_page(qtbot)
    page.resize(1100, 760)
    xlsx = tmp_path / "long_text.xlsx"
    xlsx.write_text("placeholder", encoding="utf-8")
    page._source_path = str(xlsx)
    page.open_workspace_step()
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)

    long_title = (
        "请问您对当前品牌线上线下整合营销活动以及会员积分体系后续迭代还有哪些具体改进建议与期望？*"
    )
    long_reason = (
        "Excel 中没有找到这道题对应的列，可能是导出表格时勾选了过滤或题干被修改；"
        "当前已自动回退到常规配置，如需精准反填请检查原表表头并重新导出。"
    )
    spec = make_rf_spec(
        str(xlsx),
        samples=12,
        detected_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        question_plans=[
            make_rf_plan(1, "性别", "single", column_headers=["1、性别"]),
            make_rf_plan(
                2,
                long_title,
                "multi_text",
                status=REVERSE_FILL_STATUS_FALLBACK,
                fallback_ready=True,
            ),
        ],
        issues=[
            ReverseFillIssue(
                2,
                long_title,
                "warn",
                "mapping_missing",
                long_reason,
                "可在题目设置中检查常规配置，或补齐 Excel 对应列后重试",
            )
        ],
    )
    page._preview_in_flight = False
    page._on_preview_ready(page._preview_generation, spec, "", False)
    qtbot.wait(50)

    table = page.workspace_panel.mapping_table
    assert table.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert table.textElideMode() == Qt.TextElideMode.ElideNone
    assert table.wordWrap() is True
    assert table.columnWidth(4) >= 240
    assert table.columnWidth(4) > table.columnWidth(0)
    assert table.rowHeight(1) > table.rowHeight(0)
    assert table.rowHeight(1) >= 60
    detail_item = table.item(1, 4)
    assert detail_item is not None
    assert long_reason in detail_item.toolTip()
