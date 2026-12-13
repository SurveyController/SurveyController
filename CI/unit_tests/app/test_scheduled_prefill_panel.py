from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from PySide6.QtWidgets import QDialog
from qfluentwidgets import CheckBox, LineEdit, RadioButton
from surveycore.providers.contracts import SurveyDefinition, SurveyQuestionMeta

from software.app.ai_settings_adapter import PythonAiSettingsAdapter
from software.core.scheduled_prefill import apply_prefill_rules_to_survey
from software.ui.dialogs.scheduled_manual_completion_dialog import ScheduledManualCompletionDialog
from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
from software.ui.pages.workbench.dashboard.scheduled_prefill_panel import ScheduledPrefillPanel
from software.ui.pages.workbench.session import WorkbenchState

_BEIJING_TIME = timezone(timedelta(hours=8))
_DEFAULT_KEYWORDS = ("姓名", "学号", "学院", "专业", "班级", "联系方式", "手机", "微信号", "邮箱")


def test_scheduled_prefill_panel_edit_and_signals(qtbot):
    panel = ScheduledPrefillPanel()
    qtbot.addWidget(panel)
    opens_at = datetime.now(_BEIJING_TIME) + timedelta(minutes=5)
    changed_payloads, started_hits, auto_open_hits = [], [], []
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
    assert "距离开放：" in panel.countdown_label.text() and not hasattr(panel, "recheck_btn")
    assert [panel.rules_table.horizontalHeaderItem(i).text() for i in (0, 1)] == [
        "题目关键词",
        "预填答案",
    ]
    expected_rules = [{"keyword": k, "answer": ""} for k in _DEFAULT_KEYWORDS]
    assert panel.get_rules() == expected_rules

    panel.rules_table.item(0, 1).setText("张三")
    assert changed_payloads and panel.get_rules()[0] == {"keyword": "姓名", "answer": "张三"}

    panel.clear_btn.click()
    assert panel.rules_table.rowCount() == 0
    panel.load_template_btn.click()
    assert panel.get_rules() == expected_rules

    panel.set_rules([{"keyword": "志愿部门", "answer": "技术部"}], emit_signal=True)
    ctx = panel.get_scheduled_context()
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


def test_run_setup_panel_scheduled_mode_hides_target_and_threads(qtbot):
    state, updates = WorkbenchState(), []
    state.update_settings(url="https://v.wjx.cn/vm/demo123.aspx")
    orig_update = state.update_settings
    state.update_settings = lambda **kw: (updates.append(dict(kw)), orig_update(**kw))
    fake_ctrl = SimpleNamespace(
        ai_settings=PythonAiSettingsAdapter(),
        get_random_ip_quota_snapshot=lambda: {},
        get_survey_snapshot=lambda: {"survey_provider": "wjx"},
        get_runtime_snapshot=lambda: {},
        request_toggle_random_ip=lambda _checked: True,
    )
    panel = DashboardRunSetupPanel(
        SimpleNamespace(
            workbench_state=state,
            controller=fake_ctrl,
            url_edit=SimpleNamespace(text=lambda: "https://v.wjx.cn/vm/demo123.aspx"),
        )
    )
    qtbot.addWidget(panel)

    panel.set_scheduled_mode(True)
    hidden_cards = (
        panel.target_card,
        panel.thread_card,
        panel.interval_row_widget,
        panel.quality_group,
    )
    assert all(w.isHidden() for w in hidden_cards)
    combo = panel.ai_section.ai_provider_combo
    assert panel.ai_section.ai_provider_card.titleLabel.text() == "AI 供应商协议"
    assert [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())] == [
        ("OpenAI Chat Completions 协议", "chat_completions"),
        ("OpenAI Responses 协议", "responses"),
    ]

    card = panel.scheduled_ai_review_card
    assert not card.isHidden() and card.current_mode() == "manual" and not card.isExpand
    assert (
        panel.ai_section_container.isHidden() and panel.start_btn.text() == "开始定时等待并自动提交"
    )

    card.set_mode("ai")
    assert state.snapshot().scheduled_ai_review_enabled is True
    assert state.snapshot().scheduled_wait_manual_completion is False
    assert card.isExpand is True and panel.ai_section_container.isHidden()

    idx = card.protocolCombo.findData("responses")
    assert idx >= 0
    card.protocolCombo.setCurrentIndex(idx)
    assert any(u.get("ai_api_protocol") == "responses" for u in updates)

    card.baseUrlEdit.setText("https://api.example.com/v1")
    card.baseUrlEdit.editingFinished.emit()
    card.modelEdit.setText("demo-model")
    card.modelEdit.editingFinished.emit()
    card.promptEdit.setPlainText("自定义定时复核提示词")
    snap = state.snapshot()
    assert snap.ai_base_url == "https://api.example.com/v1" and snap.ai_model == "demo-model"
    assert snap.ai_api_protocol == "responses"
    assert snap.scheduled_ai_review_system_prompt == "自定义定时复核提示词"

    card.set_mode("manual")
    assert not state.snapshot().scheduled_ai_review_enabled
    assert state.snapshot().scheduled_wait_manual_completion is True
    assert not card.isExpand and panel.ai_section_container.isHidden()

    panel.set_scheduled_mode(False)
    assert all(not w.isHidden() for w in hidden_cards)
    assert card.isHidden() and panel.start_btn.text() == "开始执行"


def test_scheduled_manual_completion_dialog_validates_and_collects_answers(qtbot):
    definition = SurveyDefinition(
        provider="wjx",
        title="定时抢填补全测试",
        questions=(
            SurveyQuestionMeta(num=1, title="姓名", type_code="1", is_text_like=True),
            SurveyQuestionMeta(num=2, title="临时验证码", type_code="1", is_text_like=True),
            SurveyQuestionMeta(
                num=3, title="意向部门", type_code="3", options=2, option_texts=["宣传部", "技术部"]
            ),
            SurveyQuestionMeta(
                num=4, title="可参加时间", type_code="4", options=2, option_texts=["周六", "周日"]
            ),
        ),
        allow_weixin=True,
    )
    q_info, entries, report = apply_prefill_rules_to_survey(
        definition,
        [{"keyword": "姓名", "answer": "张三"}],
        survey_url="https://v.wjx.cn/vm/demo123.aspx",
    )
    assert [item.question_num for item in report.pending_items] == [2, 3, 4]

    dialog = ScheduledManualCompletionDialog(
        survey_title="定时抢填补全测试", questions_info=q_info, entries=entries, report=report
    )
    qtbot.addWidget(dialog)
    dialog.submit_btn.click()
    assert dialog.result() != QDialog.DialogCode.Accepted

    edits = dialog.findChildren(LineEdit)
    assert len(edits) == 1
    edits[0].setText("PASS99")
    next(rb for rb in dialog.findChildren(RadioButton) if rb.text() == "技术部").setChecked(True)
    next(
        cb
        for cb in dialog.findChildren(CheckBox)
        if cb is not dialog.skip_duration_checkbox and cb.text() == "周日"
    ).setChecked(True)

    dialog.submit_btn.click()
    assert dialog.result() == QDialog.DialogCode.Accepted and dialog.skip_answer_duration() is True
    by_num = {int(e.question_num or 0): e for e in dialog.build_updated_entries()}
    assert by_num[1].texts == ["张三"] and by_num[2].texts == ["PASS99"]
    assert by_num[3].custom_weights == [0.0, 100.0] and by_num[4].custom_weights == [0.0, 100.0]
