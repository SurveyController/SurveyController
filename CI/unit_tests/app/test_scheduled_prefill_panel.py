from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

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
