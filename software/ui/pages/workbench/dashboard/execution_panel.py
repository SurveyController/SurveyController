from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QWidget
from qfluentwidgets import (
    FluentIcon,
    HorizontalSeparator,
    IndeterminateProgressRing,
    LargeTitleLabel,
    PrimaryPushButton,
    ProgressRing,
    ScrollArea,
    SegmentedWidget,
    StrongBodyLabel,
    SubtitleLabel,
    TransparentToolButton,
)

from software.ui.helpers.theme_style import (
    apply_segmented_item_style,
    apply_transparent_scroll_area,
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.dashboard.execution_session_grid import ExecutionSessionGrid
from software.ui.pages.workbench.dashboard.execution_visual_state import (
    _TERMINAL_ERROR_CATEGORIES,
    _format_session_name,
    _resolve_hero_status_text,
    _resolve_session_visual_mode,
    _resolve_step_percent,
)
from software.ui.pages.workbench.log_panel.page import LogPage
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox

if TYPE_CHECKING:
    from software.ui.controller.presentation import RuntimeViewDict
    from software.ui.pages.workbench.dashboard.execution_session_grid import ThreadProgress


class DashboardExecutionPanel(QWidget):
    backRequested = Signal()
    pauseRequested = Signal()
    resumeRequested = Signal()
    stopRequested = Signal()
    restartRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = False
        self._paused = False
        self._last_summary_text = ""
        self._last_overall_status_text = ""
        self._last_overall_visual_state: tuple[bool, bool, bool, int] | None = None
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()
        self.on_run_state_changed(False)

    def _build_ui(self) -> None:
        self.back_btn = TransparentToolButton(FluentIcon.RETURN, self)
        self.back_btn.setFixedSize(34, 34)
        self.back_btn.setToolTip("返回运行设置")
        self.title_label = SubtitleLabel("执行看板", self)

        container = QWidget(self)
        apply_transparent_surface(container)
        container.setMaximumWidth(860)
        container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        hero_widget = QWidget(container)
        apply_transparent_surface(hero_widget)
        ring_holder = QWidget(hero_widget)
        ring_holder.setFixedSize(108, 108)
        apply_transparent_surface(ring_holder)

        self.overall_progress_ring = ProgressRing(ring_holder)
        self.overall_progress_ring.setFixedSize(108, 108)
        self.overall_progress_ring.setStrokeWidth(8)
        self.overall_progress_ring.setTextVisible(True)
        self.overall_progress_ring.setRange(0, 100)
        self.overall_progress_ring.setValue(0)

        self.overall_indeterminate_ring = IndeterminateProgressRing(ring_holder, start=False)
        self.overall_indeterminate_ring.setFixedSize(108, 108)
        self.overall_indeterminate_ring.setStrokeWidth(8)
        self.overall_indeterminate_ring.hide()
        ring_layout = vbox(
            ring_holder,
            margins=0,
            items=(self.overall_progress_ring, self.overall_indeterminate_ring),
        )
        ring_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.summary_label = LargeTitleLabel("0 / 0 份", hero_widget)
        self.overall_status_label = StrongBodyLabel("等待开始", hero_widget)
        self.overall_status_label.setWordWrap(True)
        hbox(
            hero_widget,
            margins=8,
            spacing=28,
            items=(
                ring_holder,
                (
                    vbox(
                        margins=0,
                        spacing=10,
                        items=(None, self.summary_label, self.overall_status_label, None),
                    ),
                    1,
                ),
            ),
        )

        self.detail_segmented = SegmentedWidget(container)
        self.detail_segmented.addItem(routeKey="sessions", text="并发会话")
        self.detail_segmented.addItem(routeKey="logs", text="运行日志")
        apply_segmented_item_style(self.detail_segmented)
        self.export_log_btn = make_button("导出日志", container, icon=FluentIcon.SAVE)
        self.export_log_btn.setFixedHeight(32)
        self.export_log_btn.hide()

        self.detail_stack = QStackedWidget(container)
        apply_transparent_stacked_widget(self.detail_stack)

        sessions_scroll = ScrollArea(self.detail_stack)
        sessions_scroll.setWidgetResizable(True)
        sessions_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sessions_host = QWidget(sessions_scroll)
        apply_transparent_surface(sessions_host)
        sessions_scroll.setWidget(sessions_host)
        apply_transparent_scroll_area(sessions_scroll)
        self._session_grid = ExecutionSessionGrid(sessions_host)
        self.sessions_container = self._session_grid.container
        vbox(
            sessions_host,
            margins=(8, 4, 8, 12),
            spacing=12,
            items=(self.sessions_container, None),
        )

        self.log_panel = LogPage(self.detail_stack, embedded=True)
        self.log_panel.setObjectName("embedded_logs")
        self.detail_stack.addWidget(sessions_scroll)
        self.detail_stack.addWidget(self.log_panel)
        self.detail_stack.setCurrentWidget(sessions_scroll)
        self.detail_segmented.setCurrentItem("sessions")
        self._sessions_scroll = sessions_scroll

        vbox(
            container,
            margins=0,
            spacing=18,
            items=(
                hero_widget,
                HorizontalSeparator(container),
                hbox(
                    margins=(8, 0, 8, 0),
                    spacing=12,
                    items=(self.detail_segmented, None, self.export_log_btn),
                ),
                (self.detail_stack, 1),
            ),
        )

        self.pause_resume_btn = make_button("暂停", self, icon=FluentIcon.PAUSE)
        self.stop_btn = make_button("停止", self, icon=FluentIcon.CLOSE)
        self.restart_btn = make_button(
            "重新开始", self, icon=FluentIcon.PLAY, cls=PrimaryPushButton
        )
        for btn in (self.pause_resume_btn, self.stop_btn, self.restart_btn):
            btn.setFixedHeight(38)

        vbox(
            self,
            margins=(20, 12, 20, 16),
            spacing=12,
            items=(
                hbox(margins=0, spacing=10, items=(self.back_btn, self.title_label, None)),
                (hbox(margins=(0, 4, 0, 0), items=(None, (container, 1000), None)), 1),
                hbox(
                    margins=(0, 4, 0, 0),
                    spacing=12,
                    items=(None, self.pause_resume_btn, self.stop_btn, self.restart_btn),
                ),
            ),
        )

    def _bind_events(self) -> None:
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.pause_resume_btn.clicked.connect(self._on_pause_resume_clicked)
        self.stop_btn.clicked.connect(self.stopRequested.emit)
        self.restart_btn.clicked.connect(self.restartRequested.emit)
        self.detail_segmented.currentItemChanged.connect(self._on_detail_tab_changed)
        self.export_log_btn.clicked.connect(self.log_panel.save_logs)

    def _on_detail_tab_changed(self, route_key: str) -> None:
        is_logs = route_key == "logs"
        self.detail_stack.setCurrentWidget(self.log_panel if is_logs else self._sessions_scroll)
        self.export_log_btn.setVisible(is_logs)

    def show_logs_tab(self) -> None:
        self.detail_segmented.setCurrentItem("logs")
        self._on_detail_tab_changed("logs")

    def show_sessions_tab(self) -> None:
        self.detail_segmented.setCurrentItem("sessions")
        self._on_detail_tab_changed("sessions")

    def cleanup(self) -> None:
        self.log_panel.stop_monitoring()

    def _on_pause_resume_clicked(self) -> None:
        (self.resumeRequested if self._paused else self.pauseRequested).emit()

    def _set_summary_text(self, text: str) -> None:
        if self._last_summary_text != text:
            self._last_summary_text = text
            self.summary_label.setText(text)

    def reset_for_new_run(self, target: int = 0) -> None:
        self._clear_session_rows()
        self._paused = False
        self._set_summary_text(f"0 / {max(0, int(target or 0))} 份")
        self._last_overall_status_text = "正在初始化"
        self.overall_status_label.setText("正在初始化")
        self._last_overall_visual_state = (True, False, False, 0)
        self.overall_progress_ring.resume()
        self.overall_progress_ring.setValue(0)
        self.overall_progress_ring.hide()
        self.overall_indeterminate_ring.show()
        self.overall_indeterminate_ring.start()

    def apply_runtime_snapshot(self, snapshot: RuntimeViewDict) -> None:
        data = snapshot or {}
        paused = bool(data.get("paused"))
        phase_code = str(data.get("phase_code") or data.get("phase") or "")
        progress = data.get("progress") or {}
        current = max(0, int(progress.get("current") or 0))
        target = max(0, int(progress.get("target") or 0))
        terminal_category = str((data.get("terminal_stop") or {}).get("category") or "")
        initializing = bool((data.get("initialization") or {}).get("active")) or (
            phase_code == "initializing"
        )
        failed = phase_code == "failed" or terminal_category in _TERMINAL_ERROR_CATEGORIES

        self._paused = paused
        self._set_summary_text(f"{current} / {target} 份")
        self._apply_overall_state(
            status_text=_resolve_hero_status_text(data, current, target),
            current=current,
            target=target,
            initializing=initializing,
            paused=paused,
            failed=failed,
        )
        self._session_grid.update(
            {"threads": (data.get("threads") or {}).get("rows") or [], "paused": paused},
            default_paused=self._paused,
        )

    def update_status(self, text: str, current: int, target: int) -> None:
        cur, tgt = max(0, int(current or 0)), max(0, int(target or 0))
        status_text = str(text or "").strip()
        self._set_summary_text(f"{cur} / {tgt} 份")
        self._apply_overall_state(
            status_text=status_text or "等待开始",
            current=cur,
            target=tgt,
            initializing=(status_text == "正在初始化"),
            paused=self._paused,
            failed=False,
        )

    def _apply_overall_state(
        self,
        *,
        status_text: str,
        current: int,
        target: int,
        initializing: bool,
        paused: bool,
        failed: bool,
    ) -> None:
        resolved = status_text or "等待开始"
        if self._last_overall_status_text != resolved:
            self._last_overall_status_text = resolved
            self.overall_status_label.setText(resolved)

        pct = 0 if initializing or target <= 0 else min(100, int((current / float(target)) * 100))
        visual_state = (initializing, failed, paused, pct)
        if self._last_overall_visual_state == visual_state:
            return
        prev = self._last_overall_visual_state
        self._last_overall_visual_state = visual_state

        if initializing:
            if prev is None or not prev[0]:
                self.overall_progress_ring.hide()
                self.overall_indeterminate_ring.show()
                self.overall_indeterminate_ring.start()
            return

        if prev is None or prev[0]:
            self.overall_indeterminate_ring.stop()
            self.overall_indeterminate_ring.hide()
            self.overall_progress_ring.show()

        if failed:
            self.overall_progress_ring.setValue(pct if pct > 0 else 100)
            if prev is None or not prev[1]:
                self.overall_progress_ring.setError(True)
            return

        if paused:
            self.overall_progress_ring.setValue(pct if pct > 0 else 100)
            if prev is None or prev[1] or not prev[2]:
                self.overall_progress_ring.resume()
                self.overall_progress_ring.setPaused(True)
            return

        if prev is None or prev[1] or prev[2]:
            self.overall_progress_ring.resume()
        self.overall_progress_ring.setValue(pct)

    def on_run_state_changed(self, running: bool) -> None:
        self._running = bool(running)
        self.back_btn.setEnabled(not self._running)
        for btn in (self.pause_resume_btn, self.stop_btn):
            btn.setVisible(self._running)
            btn.setEnabled(self._running)
        self.restart_btn.setVisible(not self._running)
        self.restart_btn.setEnabled(not self._running)
        if self._running:
            self._sync_pause_button()
        else:
            self._paused = False

    def on_pause_state_changed(self, paused: bool, reason: str = "") -> None:
        _ = reason
        self._paused = bool(paused)
        self._sync_pause_button()

    def _sync_pause_button(self) -> None:
        self.pause_resume_btn.setIcon(FluentIcon.PLAY if self._paused else FluentIcon.PAUSE)
        self.pause_resume_btn.setText("继续执行" if self._paused else "暂停")

    def update_thread_progress(self, payload: ThreadProgress) -> None:
        self._session_grid.update(payload, default_paused=self._paused)

    def _clear_session_rows(self) -> None:
        self._session_grid.clear()


__all__ = [
    "DashboardExecutionPanel",
    "_format_session_name",
    "_resolve_hero_status_text",
    "_resolve_session_visual_mode",
    "_resolve_step_percent",
]
