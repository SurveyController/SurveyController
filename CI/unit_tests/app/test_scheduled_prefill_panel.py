from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QDialog
from qfluentwidgets import CheckBox, LineEdit, RadioButton
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta

from software.app.ai_settings_adapter import PythonAiSettingsAdapter
from software.core.config.schema import RuntimeConfig
from software.core.scheduled_prefill import apply_prefill_rules_to_survey
from software.ui.dialogs.scheduled_manual_completion_dialog import (
    ScheduledManualCompletionDialog,
)
from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
from software.ui.pages.workbench.dashboard.scheduled_prefill_panel import ScheduledPrefillPanel

_BEIJING_TIME = timezone(timedelta(hours=8))


def test_scheduled_prefill_panel_edit_and_signals(qtbot):
    panel = ScheduledPrefillPanel()
    qtbot.addWidget(panel)

    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=5)
    changed_payloads: list[list[dict[str, str]]] = []
    started_hits: list[bool] = []
    auto_open_hits: list[bool] = []
    panel.rulesChanged.connect(changed_payloads.append)
    panel.startRequested.connect(lambda: started_hits.append(True))
    panel.autoOpenReached.connect(lambda: auto_open_hits.append(True))

    panel.set_scheduled_context(
        url="https://v.wjx.cn/vm/demo123.aspx",
        title="2026 抢志愿报名",
        opens_at_iso=opens_at.isoformat(),
        server_offset_seconds=0.0,
        rules=[],
    )

    assert "预计开放时间：" in panel.opens_at_label.text()
    assert "距离开放：" in panel.countdown_label.text()
    assert not hasattr(panel, "recheck_btn")
    assert panel.rules_table.horizontalHeaderItem(0).text() == "题目关键词"
    assert panel.rules_table.horizontalHeaderItem(1).text() == "预填答案"
    expected_rules = [
        {"keyword": keyword, "answer": ""}
        for keyword in (
            "姓名",
            "学号",
            "学院",
            "专业",
            "班级",
            "联系方式",
            "手机",
            "微信号",
            "邮箱",
        )
    ]
    assert panel.get_rules() == expected_rules

    panel.rules_table.item(0, 1).setText("张三")
    assert changed_payloads
    rules = panel.get_rules()
    assert rules[0] == {"keyword": "姓名", "answer": "张三"}

    panel.clear_btn.click()
    assert panel.rules_table.rowCount() == 0
    panel.load_template_btn.click()
    assert panel.get_rules() == expected_rules

    panel.set_rules([{"keyword": "志愿部门", "answer": "技术部"}], emit_signal=True)
    ctx: dict[str, Any] = panel.get_scheduled_context()
    assert ctx["url"] == "https://v.wjx.cn/vm/demo123.aspx"
    assert ctx["rules"] == [{"keyword": "志愿部门", "answer": "技术部"}]

    panel.start_btn.click()
    assert started_hits == [True]

    panel.set_scheduled_context(
        url="https://v.wjx.cn/vm/demo123.aspx",
        title="2026 抢志愿报名",
        opens_at_iso=(datetime.now(_BEIJING_TIME) - timedelta(seconds=1)).isoformat(),
        server_offset_seconds=0.0,
    )
    assert auto_open_hits == [True]

    panel.stop_countdown()


class _FakeWorkbenchState(QObject):
    configChanged = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self._cfg = RuntimeConfig(url="https://v.wjx.cn/vm/demo123.aspx")
        self.updates: list[dict[str, Any]] = []

    @property
    def weixin_only(self) -> bool:
        return bool(self._cfg.weixin_only)

    @property
    def proxy_source(self) -> str:
        return str(self._cfg.proxy_source)

    def snapshot(self) -> RuntimeConfig:
        return self._cfg

    def get_entries(self) -> list[Any]:
        return list(self._cfg.question_entries or [])

    def update_settings(self, **kwargs: Any) -> None:
        self.updates.append(dict(kwargs))
        for k, v in kwargs.items():
            if hasattr(self._cfg, k):
                setattr(self._cfg, k, v)


def test_run_setup_panel_scheduled_mode_hides_target_and_threads(qtbot):
    state = _FakeWorkbenchState()
    fake_controller = SimpleNamespace(
        ai_settings=PythonAiSettingsAdapter(),
        get_random_ip_quota_snapshot=lambda: {},
        get_survey_snapshot=lambda: {"survey_provider": "wjx"},
        get_runtime_snapshot=lambda: {},
        request_toggle_random_ip=lambda _checked: True,
    )
    fake_dashboard = SimpleNamespace(
        workbench_state=state,
        controller=fake_controller,
        url_edit=SimpleNamespace(text=lambda: "https://v.wjx.cn/vm/demo123.aspx"),
    )

    panel = DashboardRunSetupPanel(fake_dashboard)
    qtbot.addWidget(panel)

    panel.set_scheduled_mode(True)
    assert panel.target_card.isHidden() is True
    assert panel.thread_card.isHidden() is True
    assert panel.interval_row_widget.isHidden() is True
    assert panel.quality_group.isHidden() is True
    assert panel.ai_section.ai_provider_card.titleLabel.text() == "AI 供应商协议"
    assert [
        (
            panel.ai_section.ai_provider_combo.itemText(i),
            panel.ai_section.ai_provider_combo.itemData(i),
        )
        for i in range(panel.ai_section.ai_provider_combo.count())
    ] == [
        ("OpenAI Chat Completions 协议", "chat_completions"),
        ("OpenAI Responses 协议", "responses"),
    ]

    assert panel.scheduled_ai_review_card.isHidden() is False
    assert panel.scheduled_ai_review_card.current_mode() == "manual"
    assert panel.scheduled_ai_review_card.isExpand is False
    assert panel.ai_section_container.isHidden() is True
    assert panel.start_btn.text() == "开始定时等待并自动提交"

    panel.scheduled_ai_review_card.set_mode("ai")
    assert state.snapshot().scheduled_ai_review_enabled is True
    assert state.snapshot().scheduled_wait_manual_completion is False
    assert panel.scheduled_ai_review_card.isExpand is True
    assert panel.ai_section_container.isHidden() is True

    responses_idx = panel.scheduled_ai_review_card.protocolCombo.findData("responses")
    assert responses_idx >= 0
    panel.scheduled_ai_review_card.protocolCombo.setCurrentIndex(responses_idx)
    assert any(u.get("ai_api_protocol") == "responses" for u in state.updates)

    panel.scheduled_ai_review_card.baseUrlEdit.setText("https://api.example.com/v1")
    panel.scheduled_ai_review_card.baseUrlEdit.editingFinished.emit()
    panel.scheduled_ai_review_card.modelEdit.setText("demo-model")
    panel.scheduled_ai_review_card.modelEdit.editingFinished.emit()
    panel.scheduled_ai_review_card.promptEdit.setPlainText("自定义定时复核提示词")
    assert state.snapshot().ai_base_url == "https://api.example.com/v1"
    assert state.snapshot().ai_model == "demo-model"
    assert state.snapshot().ai_api_protocol == "responses"
    assert state.snapshot().scheduled_ai_review_system_prompt == "自定义定时复核提示词"

    panel.scheduled_ai_review_card.set_mode("manual")
    assert state.snapshot().scheduled_ai_review_enabled is False
    assert state.snapshot().scheduled_wait_manual_completion is True
    assert panel.scheduled_ai_review_card.isExpand is False
    assert panel.ai_section_container.isHidden() is True

    panel.set_scheduled_mode(False)
    assert panel.target_card.isHidden() is False
    assert panel.thread_card.isHidden() is False
    assert panel.interval_row_widget.isHidden() is False
    assert panel.quality_group.isHidden() is False
    assert panel.scheduled_ai_review_card.isHidden() is True
    assert panel.start_btn.text() == "开始执行"


def test_scheduled_manual_completion_dialog_validates_and_collects_answers(qtbot):
    definition = SurveyDefinition(
        provider="wjx",
        title="定时抢填补全测试",
        questions=(
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(num=2, title="临时验证码", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=3,
                title="意向部门",
                type_code="3",
                options=2,
                option_texts=["宣传部", "技术部"],
            ),
            SurveyQuestionMeta(
                num=4,
                title="可参加时间",
                type_code="4",
                options=2,
                option_texts=["周六", "周日"],
            ),
        ),
        allow_weixin=True,
    )
    questions_info, entries, report = apply_prefill_rules_to_survey(
        definition,
        [{"keyword": "姓名", "answer": "张三"}],
        survey_url="https://v.wjx.cn/vm/demo123.aspx",
    )
    assert [item.question_num for item in report.pending_items] == [2, 3, 4]

    dialog = ScheduledManualCompletionDialog(
        survey_title="定时抢填补全测试",
        questions_info=questions_info,
        entries=entries,
        report=report,
    )
    qtbot.addWidget(dialog)

    dialog.submit_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted

    line_edits = dialog.findChildren(LineEdit)
    assert len(line_edits) == 1
    line_edits[0].setText("PASS99")

    radios = dialog.findChildren(RadioButton)
    tech_radio = next(rb for rb in radios if rb.text() == "技术部")
    tech_radio.setChecked(True)

    checkboxes = [
        cb for cb in dialog.findChildren(CheckBox) if cb is not dialog.skip_duration_checkbox
    ]
    sunday_cb = next(cb for cb in checkboxes if cb.text() == "周日")
    sunday_cb.setChecked(True)

    dialog.submit_btn.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.skip_answer_duration() is True

    updated = dialog.build_updated_entries()
    by_num = {int(e.question_num or 0): e for e in updated}
    assert by_num[1].texts == ["张三"]
    assert by_num[2].texts == ["PASS99"]
    assert by_num[3].custom_weights == [0.0, 100.0]
    assert by_num[4].custom_weights == [0.0, 100.0]
