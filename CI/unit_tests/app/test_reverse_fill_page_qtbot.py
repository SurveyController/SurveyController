from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QPushButton
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_STATUS_BLOCKED,
    REVERSE_FILL_STATUS_FALLBACK,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillIssue,
    ReverseFillQuestionPlan,
    ReverseFillSpec,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.pages.workbench.reverse_fill.page import ReverseFillPage

if TYPE_CHECKING:
    from software.ui.controller.run_controller import RunController


class _DummyController(QObject):
    surveySnapshotChanged = Signal(dict)
    runtimeSnapshotChanged = Signal(dict)

    def __init__(self) -> None:
        super().__init__()
        self.running = False
        self.survey_provider = "wjx"
        self.parse_calls: list[str] = []
        self.toggle_calls: list[bool] = []
        self.settings = {"random_ip_enabled": False}

    def get_runtime_snapshot(self) -> dict:
        return {
            "settings": dict(self.settings),
            "random_ip": {"loading": False, "loading_message": ""},
            "running": self.running,
        }

    def get_survey_snapshot(self) -> dict:
        return {"survey_provider": self.survey_provider}

    def parse_survey(self, url: str) -> None:
        self.parse_calls.append(url)

    def request_toggle_random_ip(self, enabled: bool) -> bool:
        self.toggle_calls.append(bool(enabled))
        self.settings["random_ip_enabled"] = bool(enabled)
        return True


def _make_page(qtbot) -> ReverseFillPage:
    controller = _DummyController()
    page = ReverseFillPage(cast("RunController", controller))
    qtbot.addWidget(page)
    page.show()
    return page


def _ready_page(qtbot) -> ReverseFillPage:
    page = _make_page(qtbot)
    page._run_coordinator = SimpleNamespace(has_question_entries=lambda: True)
    page.url_edit.setText("https://www.wjx.cn/vm/demo.aspx")
    page._parsed_url = "https://www.wjx.cn/vm/demo.aspx"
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


def test_reverse_fill_step_navigation_and_continue_button(qtbot) -> None:
    page = _ready_page(qtbot)
    assert page.main_stack.currentWidget() is page.entry_panel
    assert page.entry_panel.continue_btn.isHidden() is False
    assert "满意度调查" in page.entry_panel.continue_btn.text()

    page.entry_panel.continue_btn.click()
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)
    assert page.workspace_panel.body_stack.currentWidget() is page.workspace_panel.empty_view

    page.workspace_panel.back_btn.click()
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.entry_panel)

    page._parse_requested_from_reverse_fill = True
    page.present_parse_succeeded(
        [SurveyQuestionMeta(num=1, title="性别", type_code="3", option_texts=["男", "女"])],
        "满意度调查",
    )
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)

    page.url_edit.setText("https://www.wjx.cn/vm/other.aspx")
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.entry_panel)
    assert page.entry_panel.continue_btn.isHidden() is True


def test_reverse_fill_workspace_states_filtering_and_no_middle_dot(qtbot, tmp_path) -> None:
    page = _ready_page(qtbot)
    xlsx = tmp_path / "sample.xlsx"
    xlsx.write_text("placeholder", encoding="utf-8")
    page._source_path = str(xlsx)
    page.open_workspace_step()
    qtbot.waitUntil(lambda: page.main_stack.currentWidget() is page.workspace_panel)

    page._preview_in_flight = True
    page.workspace_panel.show_loading_state(str(xlsx))
    assert page.workspace_panel.body_stack.currentWidget() is page.workspace_panel.loading_view
    assert page.workspace_panel.loading_ring.property("surveycontroller_active") is True
    page.workspace_panel.update_loading_progress("samples", 3, 6)
    assert page.workspace_panel.loading_progress_bar.isHidden() is False
    assert page.workspace_panel.loading_progress_bar.value() == 50

    spec = ReverseFillSpec(
        source_path=str(xlsx),
        selected_format=REVERSE_FILL_FORMAT_AUTO,
        detected_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        start_row=1,
        total_samples=10,
        available_samples=10,
        target_num=10,
        question_plans=[
            ReverseFillQuestionPlan(
                question_num=1,
                title="性别",
                question_type="single",
                status=REVERSE_FILL_STATUS_REVERSE,
                column_headers=["1、性别"],
            ),
            ReverseFillQuestionPlan(
                question_num=2,
                title="建议",
                question_type="text",
                status=REVERSE_FILL_STATUS_FALLBACK,
                column_headers=[],
                fallback_ready=True,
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

    ws = page.workspace_panel
    assert ws.loading_ring.property("surveycontroller_active") is False
    assert ws.body_stack.currentWidget() is ws.result_scroll
    assert ws.hero_metric_label.text() == "10 份"
    assert ws.open_wizard_btn.isHidden() is False
    assert ws.filter_segmented.isHidden() is False
    assert ws.mapping_table.rowCount() == 2
    assert page.start_btn.isEnabled() is True

    ws.filter_segmented.setCurrentItem("issues")
    assert ws.mapping_table.rowCount() == 1
    ws.filter_segmented.setCurrentItem("all")
    assert ws.mapping_table.rowCount() == 2

    changes: list[dict] = []
    page.configurationChanged.connect(changes.append)
    ws.format_combo.setCurrentIndex(1)
    ws.start_row_spin.setValue(2)
    assert any("reverse_fill_format" in item for item in changes)
    assert any(item == {"reverse_fill_start_row": 2} for item in changes)

    for label in page.findChildren(QLabel):
        assert "·" not in label.text()
    for btn in page.findChildren(QPushButton):
        assert "·" not in btn.text()


def test_reverse_fill_blocking_error_and_running_states(qtbot, tmp_path) -> None:
    page = _ready_page(qtbot)
    xlsx = tmp_path / "sample.xlsx"
    xlsx.write_text("placeholder", encoding="utf-8")
    page._source_path = str(xlsx)
    page.open_workspace_step()

    blocked_spec = ReverseFillSpec(
        source_path=str(xlsx),
        selected_format=REVERSE_FILL_FORMAT_AUTO,
        detected_format=REVERSE_FILL_FORMAT_AUTO,
        start_row=1,
        total_samples=5,
        available_samples=5,
        target_num=5,
        question_plans=[
            ReverseFillQuestionPlan(
                question_num=1,
                title="性别",
                question_type="single",
                status=REVERSE_FILL_STATUS_BLOCKED,
                column_headers=[],
            )
        ],
        issues=[
            ReverseFillIssue(1, "性别", "block", "mapping_missing", "未找到对应列", "请先处理")
        ],
    )
    page._on_preview_ready(page._preview_generation, blocked_spec, "", False)
    assert page.start_btn.isEnabled() is False
    assert page.workspace_panel.error_detail_label.isHidden() is False

    ok_spec = ReverseFillSpec(
        source_path=str(xlsx),
        selected_format=REVERSE_FILL_FORMAT_AUTO,
        detected_format=REVERSE_FILL_FORMAT_AUTO,
        start_row=1,
        total_samples=5,
        available_samples=5,
        target_num=5,
        question_plans=[
            ReverseFillQuestionPlan(
                question_num=1,
                title="性别",
                question_type="single",
                status=REVERSE_FILL_STATUS_REVERSE,
                column_headers=["1、性别"],
            )
        ],
        issues=[],
    )
    page._on_preview_ready(page._preview_generation, ok_spec, "", False)
    assert page.start_btn.isEnabled() is True

    page.on_run_state_changed(True)
    assert page.start_btn.isEnabled() is False
    assert page.start_btn.text() == "执行中..."
    assert page.workspace_panel.threads_card.isEnabled() is False
    assert page.workspace_panel.options_card.isEnabled() is False

    page.update_status("运行中", 5, 5)
    page.on_run_state_changed(False)
    assert page.start_btn.isEnabled() is True
    assert page.start_btn.text() == "重新开始"

    page._on_preview_ready(page._preview_generation, None, "文件损坏", False)
    assert page.workspace_panel.hero_metric_label.text() == "无法导入"
    assert page.workspace_panel.retry_file_btn.isHidden() is False
    assert page.start_btn.isEnabled() is False
