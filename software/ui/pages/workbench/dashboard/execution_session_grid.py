from __future__ import annotations

import contextlib
from typing import TypedDict

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QStackedWidget, QWidget
from qfluentwidgets import BodyLabel, ProgressBar, StrongBodyLabel
from shiboken6 import isValid

from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.pages.workbench.dashboard.execution_visual_state import (
    _format_session_name,
    _resolve_session_visual_mode,
    _resolve_step_percent,
)
from software.ui.pages.workbench.shared.layout_helpers import hbox, vbox
from software.ui.widgets.indeterminate_progress import IndeterminateProgressBar

_STEP_ANIMATION_MS = 140


class SessionProgress(TypedDict, total=False):
    thread_name: str
    display_name: str
    status_text: str
    step_current: int
    step_total: int
    running: bool
    progress_kind: str


class ThreadProgress(TypedDict, total=False):
    threads: list[SessionProgress]
    paused: bool


class SessionRow(TypedDict):
    widget: QWidget
    name: StrongBodyLabel
    status: BodyLabel
    pct: StrongBodyLabel
    bar_stack: QStackedWidget
    step_bar: ProgressBar
    step_busy_bar: IndeterminateProgressBar | None
    step_anim: QPropertyAnimation | None
    display_name: str
    raw_display_name: str
    status_text: str
    pct_text: str
    visual_mode: str
    target_pct: int
    last_sig: tuple[str | None, int, int, bool, str, bool] | None


class ExecutionSessionGrid:
    def __init__(self, parent: QWidget) -> None:
        self.container = QWidget(parent)
        apply_transparent_surface(self.container)
        self.layout = QGridLayout(self.container)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setHorizontalSpacing(28)
        self.layout.setVerticalSpacing(20)
        self.rows: dict[str, SessionRow] = {}
        self.order: list[str] = []

    def update(self, payload: ThreadProgress, *, default_paused: bool) -> None:
        data = payload or {}
        raw_rows = data.get("threads") or ()
        global_paused = bool(data.get("paused", default_paused))
        seen_names: list[str] = []
        seen_set: set[str] = set()
        prev_updates = self.container.updatesEnabled()
        updates_disabled = False

        def _disable_updates() -> None:
            nonlocal updates_disabled
            if not updates_disabled and prev_updates:
                self.container.setUpdatesEnabled(False)
                updates_disabled = True

        if len(raw_rows) > 8:
            _disable_updates()
        try:
            for index, item in enumerate(raw_rows):
                if not isinstance(item, dict):
                    continue
                thread_name = str(item.get("thread_name") or f"Slot-{index + 1}").strip()
                if not thread_name or thread_name in seen_set:
                    continue
                seen_names.append(thread_name)
                seen_set.add(thread_name)
                raw_display = str(item.get("thread_display_name") or "")
                row = self.rows.get(thread_name)
                if row is None:
                    _disable_updates()
                    row = self._create_session_row(_format_session_name(thread_name, raw_display))
                    self.rows[thread_name] = row
                elif row["raw_display_name"] != raw_display:
                    row["raw_display_name"] = raw_display
                    display_name = _format_session_name(thread_name, raw_display)
                    if row["display_name"] != display_name:
                        row["display_name"] = display_name
                        row["name"].setText(display_name)

                raw_status = item.get("status_text")
                raw_cur = item.get("step_current") or 0
                raw_tot = item.get("step_total") or 0
                item_running = bool(item.get("running", False))
                raw_kind = item.get("progress_kind") or ""
                row_sig = (raw_status, raw_cur, raw_tot, item_running, raw_kind, global_paused)
                if row["last_sig"] == row_sig:
                    continue
                row["last_sig"] = row_sig

                status_text = (
                    raw_status
                    if type(raw_status) is str and raw_status
                    else (str(raw_status or "").strip() or "等待中")
                )
                step_cur = (
                    raw_cur if type(raw_cur) is int and raw_cur >= 0 else max(0, int(raw_cur))
                )
                step_tot = (
                    raw_tot if type(raw_tot) is int and raw_tot >= 0 else max(0, int(raw_tot))
                )
                progress_kind = raw_kind if type(raw_kind) is str else str(raw_kind)

                if row["status_text"] != status_text:
                    row["status_text"] = status_text
                    row["status"].setText(status_text)

                mode = _resolve_session_visual_mode(
                    status_text=status_text,
                    progress_kind=progress_kind,
                    item_running=item_running,
                    step_total=step_tot,
                    global_paused=global_paused,
                )
                self._apply_session_row_visual(
                    row=row,
                    mode=mode,
                    status_text=status_text,
                    step_current=step_cur,
                    step_total=step_tot,
                    item_running=item_running,
                    animate_progress=len(raw_rows) <= 16,
                )

            if stale := [name for name in self.rows if name not in seen_set]:
                _disable_updates()
                for name in stale:
                    if (row := self.rows.pop(name, None)) is not None:
                        self._dispose_session_widget(row)

            if seen_names != self.order:
                _disable_updates()
                self.order = seen_names
                self._relayout()
        finally:
            if updates_disabled:
                self.container.setUpdatesEnabled(prev_updates)

    def clear(self) -> None:
        for row in list(self.rows.values()):
            self._dispose_session_widget(row)
        self.rows.clear()
        self.order.clear()

    def _create_session_row(self, display_name: str) -> SessionRow:
        cell = QWidget(self.container)
        apply_transparent_surface(cell)
        cell.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        name_label = StrongBodyLabel(display_name, cell)
        status_label = BodyLabel("等待中", cell)
        pct_label = StrongBodyLabel("0%", cell)
        pct_label.setMinimumWidth(42)
        pct_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        bar_stack = QStackedWidget(cell)
        bar_stack.setFixedHeight(6)
        step_bar = ProgressBar(bar_stack)
        step_bar.setRange(0, 100)
        step_bar.setValue(0)
        bar_stack.addWidget(step_bar)
        bar_stack.setCurrentIndex(0)

        vbox(
            cell,
            margins=(0, 2, 0, 2),
            spacing=6,
            items=(
                hbox(margins=0, spacing=8, items=(name_label, (status_label, 1), pct_label)),
                bar_stack,
            ),
        )
        return {
            "widget": cell,
            "name": name_label,
            "status": status_label,
            "pct": pct_label,
            "bar_stack": bar_stack,
            "step_bar": step_bar,
            "step_busy_bar": None,
            "step_anim": None,
            "display_name": display_name,
            "raw_display_name": "",
            "status_text": "等待中",
            "pct_text": "0%",
            "visual_mode": "normal",
            "target_pct": 0,
            "last_sig": None,
        }

    def _relayout(self) -> None:
        while self.layout.count():
            self.layout.takeAt(0)
        cols = 2 if len(self.order) > 1 else 1
        for col in range(2):
            self.layout.setColumnStretch(col, 1 if col < cols else 0)
        for idx, name in enumerate(self.order):
            row = self.rows.get(name)
            widget = row.get("widget") if row is not None else None
            if widget is not None and isValid(widget):
                self.layout.addWidget(widget, idx // cols, idx % cols)

    @staticmethod
    def _set_pct_text(row: SessionRow, text: str) -> None:
        if row["pct_text"] != text:
            row["pct_text"] = text
            row["pct"].setText(text)

    def _apply_session_row_visual(
        self,
        *,
        row: SessionRow,
        mode: str,
        status_text: str,
        step_current: int,
        step_total: int,
        item_running: bool,
        animate_progress: bool = True,
    ) -> None:
        bar_stack: QStackedWidget = row["bar_stack"]
        step_bar: ProgressBar = row["step_bar"]
        step_busy_bar: IndeterminateProgressBar | None = row["step_busy_bar"]
        prev_mode = row["visual_mode"]

        if mode == "loading":
            if prev_mode != "loading":
                self._stop_step_animation(row)
                if step_busy_bar is None:
                    step_busy_bar = IndeterminateProgressBar(start=False, parent=bar_stack)
                    bar_stack.addWidget(step_busy_bar)
                    row["step_busy_bar"] = step_busy_bar
                bar_stack.setCurrentIndex(1)
                if animate_progress or not step_busy_bar.isStarted():
                    step_busy_bar.start()
                row["visual_mode"] = "loading"
            self._set_pct_text(row, "...")
            return

        if prev_mode == "loading":
            if step_busy_bar is not None and animate_progress:
                step_busy_bar.stop()
            bar_stack.setCurrentIndex(0)

        if mode in ("error", "paused"):
            target_pct = _resolve_step_percent(step_current, step_total)
            self._set_step_bar_value(row, target_pct if target_pct > 0 else 100, animate=False)
            if prev_mode != mode:
                if mode == "error":
                    step_bar.setError(True)
                else:
                    step_bar.resume()
                    step_bar.setPaused(True)
                row["visual_mode"] = mode
            fallback = "异常" if mode == "error" else "暂停"
            self._set_pct_text(row, f"{target_pct}%" if step_total > 0 else fallback)
            return

        if prev_mode != "normal":
            step_bar.resume()
            row["visual_mode"] = "normal"
        target_pct = (
            100
            if (not item_running and status_text == "已完成")
            else _resolve_step_percent(step_current, step_total)
        )
        self._set_step_bar_value(row, target_pct, animate=animate_progress)
        self._set_pct_text(row, f"{target_pct}%")

    @staticmethod
    def _stop_step_animation(row: SessionRow) -> None:
        if (anim := row.get("step_anim")) is not None:
            with contextlib.suppress(RuntimeError):
                anim.stop()

    def _set_step_bar_value(self, row: SessionRow, target_value: int, *, animate: bool) -> None:
        step_bar: ProgressBar = row["step_bar"]
        normalized = max(0, min(100, int(target_value)))
        if row["target_pct"] == normalized and int(step_bar.value()) == normalized:
            return
        row["target_pct"] = normalized
        if not animate:
            self._stop_step_animation(row)
            if int(step_bar.value()) != normalized:
                step_bar.setValue(normalized)
            return
        anim: QPropertyAnimation | None = row.get("step_anim")
        if anim is None:
            anim = QPropertyAnimation(step_bar, QByteArray(b"value"), row["widget"])
            anim.setDuration(_STEP_ANIMATION_MS)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            row["step_anim"] = anim
        current_value = int(step_bar.value())
        if current_value == normalized:
            return
        try:
            anim.stop()
            anim.setStartValue(current_value)
            anim.setEndValue(normalized)
            anim.start()
        except Exception:
            step_bar.setValue(normalized)

    def _dispose_session_widget(self, row: SessionRow) -> None:
        self._stop_step_animation(row)
        if (busy_bar := row.get("step_busy_bar")) is not None:
            with contextlib.suppress(RuntimeError):
                busy_bar.stop()
        widget = row.get("widget")
        if widget is None:
            return
        try:
            if isValid(widget):
                self.layout.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        except Exception:
            pass
