from __future__ import annotations

from software.ui.pages.workbench.dashboard.execution_panel import DashboardExecutionPanel


def _row(name: str, status: str, kind: str, *, ok=0, fail=0, cur=0, tot=0, running=True) -> dict:
    return dict(
        thread_name=name,
        status_text=status,
        success_count=ok,
        fail_count=fail,
        step_current=cur,
        step_total=tot,
        running=running,
        progress_kind=kind,
    )


def test_execution_panel_progress_and_controls(qtbot) -> None:
    panel = DashboardExecutionPanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.reset_for_new_run(10)
    assert panel.overall_status_label.text() == "正在初始化"

    panel.on_run_state_changed(True)
    assert not panel.back_btn.isEnabled() and not panel.pause_resume_btn.isHidden()
    assert not panel.stop_btn.isHidden() and panel.restart_btn.isHidden()

    panel.apply_runtime_snapshot(
        dict(
            running=True,
            paused=False,
            phase_code="running",
            status_text="已提交 1/4 份 | 提交连续失败 0 次",
            progress={"current": 1, "target": 4, "consecutive_failures": 0},
            threads=dict(
                num_threads=4,
                per_thread_target=1,
                rows=[
                    _row("Slot-1", "构造答案", "waiting", ok=1, cur=2, tot=4),
                    _row("Slot-2", "正在提交", "submitting"),
                    _row("Slot-3", "失败重试", "unknown", fail=1),
                    _row("Slot-4", "网络请求失败", "failed", fail=1, running=False),
                ],
            ),
        )
    )
    assert (
        panel.summary_label.text() == "1 / 4 份" and panel.overall_status_label.text() == "执行中"
    )
    assert {r["name"].text(): r["status"].text() for r in panel._session_grid.rows.values()} == {
        "会话 1": "构造答案",
        "会话 2": "正在提交",
        "会话 3": "失败重试",
        "会话 4": "网络请求失败",
    }
    assert panel._session_grid.rows["Slot-1"]["pct"].text() == "50%"

    with qtbot.waitSignal(panel.pauseRequested):
        panel.pause_resume_btn.click()

    panel.apply_runtime_snapshot(
        dict(
            running=True,
            paused=True,
            phase_code="paused",
            pause_reason="用户手动暂停",
            status_text="已暂停 2/10 份 | 提交连续失败 0 次 | 用户手动暂停",
            progress={"current": 2, "target": 10, "consecutive_failures": 0},
            threads={"rows": []},
        )
    )
    panel.on_pause_state_changed(True, "用户手动暂停")
    assert panel.overall_status_label.text() == "已暂停"
    assert panel.pause_resume_btn.text() == "继续执行"
    with qtbot.waitSignal(panel.resumeRequested):
        panel.pause_resume_btn.click()
    with qtbot.waitSignal(panel.stopRequested):
        panel.stop_btn.click()

    panel.on_run_state_changed(False)
    assert panel.back_btn.isEnabled() and panel.pause_resume_btn.isHidden()
    assert panel.stop_btn.isHidden() and not panel.restart_btn.isHidden()
