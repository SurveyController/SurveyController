from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon,
    HorizontalSeparator,
    IndeterminateProgressRing,
    LargeTitleLabel,
    PrimaryPushButton,
    ProgressRing,
    PushButton,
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
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 16)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)

        self.back_btn = TransparentToolButton(FluentIcon.RETURN, self)
        self.back_btn.setFixedSize(34, 34)
        self.back_btn.setToolTip("返回运行设置")
        header_row.addWidget(self.back_btn)

        self.title_label = SubtitleLabel("执行看板", self)
        header_row.addWidget(self.title_label)
        header_row.addStretch(1)
        root.addLayout(header_row)

        center_row = QHBoxLayout()
        center_row.setContentsMargins(0, 4, 0, 0)
        center_row.addStretch(1)

        container = QWidget(self)
        apply_transparent_surface(container)
        container.setMaximumWidth(860)
        container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(18)

        hero_widget = QWidget(container)
        apply_transparent_surface(hero_widget)
        hero_layout = QHBoxLayout(hero_widget)
        hero_layout.setContentsMargins(8, 8, 8, 8)
        hero_layout.setSpacing(28)

        ring_holder = QWidget(hero_widget)
        ring_holder.setFixedSize(108, 108)
        apply_transparent_surface(ring_holder)
        ring_layout = QVBoxLayout(ring_holder)
        ring_layout.setContentsMargins(0, 0, 0, 0)
        ring_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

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

        ring_layout.addWidget(self.overall_progress_ring)
        ring_layout.addWidget(self.overall_indeterminate_ring)
        hero_layout.addWidget(ring_holder)

        hero_info = QVBoxLayout()
        hero_info.setContentsMargins(0, 0, 0, 0)
        hero_info.setSpacing(10)
        hero_info.addStretch(1)

        self.summary_label = LargeTitleLabel("0 / 0 份", hero_widget)
        hero_info.addWidget(self.summary_label)

        self.overall_status_label = StrongBodyLabel("等待开始", hero_widget)
        self.overall_status_label.setWordWrap(True)
        hero_info.addWidget(self.overall_status_label)
        hero_info.addStretch(1)
        hero_layout.addLayout(hero_info, 1)

        container_layout.addWidget(hero_widget)
        container_layout.addWidget(HorizontalSeparator(container))

        tabs_row = QHBoxLayout()
        tabs_row.setContentsMargins(8, 0, 8, 0)
        tabs_row.setSpacing(12)

        self.detail_segmented = SegmentedWidget(container)
        self.detail_segmented.addItem(routeKey="sessions", text="并发会话")
        self.detail_segmented.addItem(routeKey="logs", text="运行日志")
        apply_segmented_item_style(self.detail_segmented)
        tabs_row.addWidget(self.detail_segmented)
        tabs_row.addStretch(1)

        self.export_log_btn = PushButton(FluentIcon.SAVE, "导出日志", container)
        self.export_log_btn.setFixedHeight(32)
        self.export_log_btn.hide()
        tabs_row.addWidget(self.export_log_btn)
        container_layout.addLayout(tabs_row)

        self.detail_stack = QStackedWidget(container)
        apply_transparent_stacked_widget(self.detail_stack)

        sessions_scroll = ScrollArea(self.detail_stack)
        sessions_scroll.setWidgetResizable(True)
        sessions_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sessions_host = QWidget(sessions_scroll)
        apply_transparent_surface(sessions_host)
        sessions_scroll.setWidget(sessions_host)
        apply_transparent_scroll_area(sessions_scroll)

        sessions_host_layout = QVBoxLayout(sessions_host)
        sessions_host_layout.setContentsMargins(8, 4, 8, 12)
        sessions_host_layout.setSpacing(12)

        self._session_grid = ExecutionSessionGrid(sessions_host)
        self.sessions_container = self._session_grid.container
        sessions_host_layout.addWidget(self.sessions_container)
        sessions_host_layout.addStretch(1)

        self.log_panel = LogPage(self.detail_stack, embedded=True)
        self.log_panel.setObjectName("embedded_logs")

        self.detail_stack.addWidget(sessions_scroll)
        self.detail_stack.addWidget(self.log_panel)
        self.detail_stack.setCurrentWidget(sessions_scroll)
        self.detail_segmented.setCurrentItem("sessions")
        self._sessions_scroll = sessions_scroll

        container_layout.addWidget(self.detail_stack, 1)

        center_row.addWidget(container, 1000)
        center_row.addStretch(1)
        root.addLayout(center_row, 1)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 4, 0, 0)
        footer_row.setSpacing(12)
        footer_row.addStretch(1)

        self.pause_resume_btn = PushButton(FluentIcon.PAUSE, "暂停", self)
        self.pause_resume_btn.setFixedHeight(38)
        footer_row.addWidget(self.pause_resume_btn)

        self.stop_btn = PushButton(FluentIcon.CLOSE, "停止", self)
        self.stop_btn.setFixedHeight(38)
        footer_row.addWidget(self.stop_btn)

        self.restart_btn = PrimaryPushButton(FluentIcon.PLAY, "重新开始", self)
        self.restart_btn.setFixedHeight(38)
        footer_row.addWidget(self.restart_btn)

        root.addLayout(footer_row)

    def _bind_events(self) -> None:
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.pause_resume_btn.clicked.connect(self._on_pause_resume_clicked)
        self.stop_btn.clicked.connect(self.stopRequested.emit)
        self.restart_btn.clicked.connect(self.restartRequested.emit)
        self.detail_segmented.currentItemChanged.connect(self._on_detail_tab_changed)
        self.export_log_btn.clicked.connect(self.log_panel.save_logs)

    def _on_detail_tab_changed(self, route_key: str) -> None:
        if route_key == "logs":
            self.detail_stack.setCurrentWidget(self.log_panel)
            self.export_log_btn.show()
            return
        self.detail_stack.setCurrentWidget(self._sessions_scroll)
        self.export_log_btn.hide()

    def show_logs_tab(self) -> None:
        self.detail_segmented.setCurrentItem("logs")
        self._on_detail_tab_changed("logs")

    def show_sessions_tab(self) -> None:
        self.detail_segmented.setCurrentItem("sessions")
        self._on_detail_tab_changed("sessions")

    def cleanup(self) -> None:
        self.log_panel.stop_monitoring()

    def _on_pause_resume_clicked(self) -> None:
        if self._paused:
            self.resumeRequested.emit()
        else:
            self.pauseRequested.emit()

    def reset_for_new_run(self, target: int = 0) -> None:
        self._clear_session_rows()
        self._paused = False
        normalized_target = max(0, int(target or 0))
        summary_text = f"0 / {normalized_target} 份"
        self._last_summary_text = summary_text
        self.summary_label.setText(summary_text)
        self._last_overall_status_text = "正在初始化"
        self.overall_status_label.setText("正在初始化")
        self._last_overall_visual_state = (True, False, False, 0)
        self.overall_progress_ring.resume()
        self.overall_progress_ring.setValue(0)
        self.overall_progress_ring.hide()
        self.overall_indeterminate_ring.show()
        self.overall_indeterminate_ring.start()

    def apply_runtime_snapshot(self, snapshot: dict[str, Any]) -> None:
        data = snapshot or {}
        paused = bool(data.get("paused"))
        phase_code = str(data.get("phase_code") or data.get("phase") or "")
        progress = data.get("progress") or {}
        current = max(0, int(progress.get("current") or 0))
        target = max(0, int(progress.get("target") or 0))
        terminal = data.get("terminal_stop") or {}
        terminal_category = str(terminal.get("category") or "")
        initializing = bool((data.get("initialization") or {}).get("active")) or (
            phase_code == "initializing"
        )
        failed = phase_code == "failed" or terminal_category in _TERMINAL_ERROR_CATEGORIES

        self._paused = paused
        summary_text = f"{current} / {target} 份"
        if self._last_summary_text != summary_text:
            self._last_summary_text = summary_text
            self.summary_label.setText(summary_text)

        self._apply_overall_state(
            status_text=_resolve_hero_status_text(data, current, target),
            current=current,
            target=target,
            initializing=initializing,
            paused=paused,
            failed=failed,
        )
        threads = data.get("threads") or {}
        self._session_grid.update(
            {
                "threads": threads.get("rows") or (),
                "paused": paused,
            },
            default_paused=self._paused,
        )

    def update_status(self, text: str, current: int, target: int) -> None:
        cur = max(0, int(current or 0))
        tgt = max(0, int(target or 0))
        status_text = str(text or "").strip()
        summary_text = f"{cur} / {tgt} 份"
        if self._last_summary_text != summary_text:
            self._last_summary_text = summary_text
            self.summary_label.setText(summary_text)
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
        resolved_status = status_text or "等待开始"
        if self._last_overall_status_text != resolved_status:
            self._last_overall_status_text = resolved_status
            self.overall_status_label.setText(resolved_status)

        pct = 0
        if not initializing and target > 0:
            pct = min(100, int((current / float(target)) * 100))

        visual_state = (initializing, failed, paused, pct)
        if self._last_overall_visual_state == visual_state:
            return
        prev_state = self._last_overall_visual_state
        self._last_overall_visual_state = visual_state

        if initializing:
            if prev_state is None or not prev_state[0]:
                self.overall_progress_ring.hide()
                self.overall_indeterminate_ring.show()
                self.overall_indeterminate_ring.start()
            return

        if prev_state is None or prev_state[0]:
            self.overall_indeterminate_ring.stop()
            self.overall_indeterminate_ring.hide()
            self.overall_progress_ring.show()

        if failed:
            self.overall_progress_ring.setValue(pct if pct > 0 else 100)
            if prev_state is None or not prev_state[1]:
                self.overall_progress_ring.setError(True)
            return

        if paused:
            self.overall_progress_ring.setValue(pct if pct > 0 else 100)
            if prev_state is None or prev_state[1] or not prev_state[2]:
                self.overall_progress_ring.resume()
                self.overall_progress_ring.setPaused(True)
            return

        if prev_state is None or prev_state[1] or prev_state[2]:
            self.overall_progress_ring.resume()
        self.overall_progress_ring.setValue(pct)

    def on_run_state_changed(self, running: bool) -> None:
        self._running = bool(running)
        self.back_btn.setEnabled(not self._running)
        if self._running:
            self.pause_resume_btn.show()
            self.pause_resume_btn.setEnabled(True)
            self.stop_btn.show()
            self.stop_btn.setEnabled(True)
            self.restart_btn.hide()
            self.restart_btn.setEnabled(False)
            self._sync_pause_button()
            return

        self._paused = False
        self.pause_resume_btn.hide()
        self.pause_resume_btn.setEnabled(False)
        self.stop_btn.hide()
        self.stop_btn.setEnabled(False)
        self.restart_btn.show()
        self.restart_btn.setEnabled(True)

    def on_pause_state_changed(self, paused: bool, reason: str = "") -> None:
        _ = reason
        self._paused = bool(paused)
        self._sync_pause_button()

    def _sync_pause_button(self) -> None:
        if self._paused:
            self.pause_resume_btn.setIcon(FluentIcon.PLAY)
            self.pause_resume_btn.setText("继续执行")
        else:
            self.pause_resume_btn.setIcon(FluentIcon.PAUSE)
            self.pause_resume_btn.setText("暂停")

    def update_thread_progress(self, payload: dict[str, Any]) -> None:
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
