from __future__ import annotations

from typing import Any

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import ProgressBar
from shiboken6 import isValid

from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.pages.workbench.dashboard.execution_visual_state import (
    _format_session_name,
    _resolve_session_visual_mode,
    _resolve_step_percent,
)
from software.ui.widgets.indeterminate_progress import IndeterminateProgressBar

_STEP_ANIMATION_MS = 140


class ExecutionSessionGrid:
    def __init__(self, parent: QWidget) -> None:
        self.container = QWidget(parent)
        apply_transparent_surface(self.container)
        self.layout = QGridLayout(self.container)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setHorizontalSpacing(28)
        self.layout.setVerticalSpacing(20)
        self.rows: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        base_font = self.container.font()
        self._strong_font = QFont(base_font)
        self._strong_font.setPixelSize(14)
        self._strong_font.setWeight(QFont.Weight.DemiBold)
        self._body_font = QFont(base_font)
        self._body_font.setPixelSize(14)

    def update(self, payload: dict[str, Any], *, default_paused: bool) -> None:
        data = payload or {}
        raw_rows = data.get("threads") or ()
        global_paused = bool(data.get("paused", default_paused))
        seen_names: list[str] = []
        seen_set: set[str] = set()
        batch_updates = len(raw_rows) > 8
        prev_updates = self.container.updatesEnabled()
        updates_disabled = False
        if batch_updates and prev_updates:
            self.container.setUpdatesEnabled(False)
            updates_disabled = True
        try:
            for index, item in enumerate(raw_rows):
                if not isinstance(item, dict):
                    continue
                thread_name = str(item.get("thread_name") or f"Slot-{index + 1}").strip()
                if not thread_name or thread_name in seen_set:
                    continue
                seen_names.append(thread_name)
                seen_set.add(thread_name)
                row = self.rows.get(thread_name)
                if row is None:
                    if not updates_disabled and prev_updates:
                        self.container.setUpdatesEnabled(False)
                        updates_disabled = True
                    display_name = _format_session_name(
                        thread_name,
                        str(item.get("thread_display_name") or ""),
                    )
                    row = self._create_session_row(display_name)
                    self.rows[thread_name] = row
                else:
                    raw_display = str(item.get("thread_display_name") or "")
                    if row["raw_display_name"] != raw_display:
                        row["raw_display_name"] = raw_display
                        display_name = _format_session_name(thread_name, raw_display)
                        if row["display_name"] != display_name:
                            row["display_name"] = display_name
                            row["name"].setText(display_name)

                raw_status = item.get("status_text")
                raw_step_current = item.get("step_current") or 0
                raw_step_total = item.get("step_total") or 0
                item_running = bool(item.get("running", False))
                raw_progress_kind = item.get("progress_kind") or ""
                row_sig = (
                    raw_status,
                    raw_step_current,
                    raw_step_total,
                    item_running,
                    raw_progress_kind,
                    global_paused,
                )
                if row["last_sig"] == row_sig:
                    continue
                row["last_sig"] = row_sig

                status_text = (
                    raw_status
                    if type(raw_status) is str and raw_status
                    else (str(raw_status or "").strip() or "等待中")
                )
                step_current = (
                    raw_step_current
                    if type(raw_step_current) is int and raw_step_current >= 0
                    else max(0, int(raw_step_current))
                )
                step_total = (
                    raw_step_total
                    if type(raw_step_total) is int and raw_step_total >= 0
                    else max(0, int(raw_step_total))
                )
                progress_kind = (
                    raw_progress_kind if type(raw_progress_kind) is str else str(raw_progress_kind)
                )

                if row["status_text"] != status_text:
                    row["status_text"] = status_text
                    row["status"].setText(status_text)

                mode = _resolve_session_visual_mode(
                    status_text=status_text,
                    progress_kind=progress_kind,
                    item_running=item_running,
                    step_total=step_total,
                    global_paused=global_paused,
                )
                self._apply_session_row_visual(
                    row=row,
                    mode=mode,
                    status_text=status_text,
                    step_current=step_current,
                    step_total=step_total,
                    item_running=item_running,
                    animate_progress=len(raw_rows) <= 16,
                )

            stale = [name for name in self.rows if name not in seen_set]
            if stale:
                if not updates_disabled and prev_updates:
                    self.container.setUpdatesEnabled(False)
                    updates_disabled = True
                for name in stale:
                    row = self.rows.pop(name, None)
                    if row is not None:
                        self._dispose_session_widget(row)

            if seen_names != self.order:
                if not updates_disabled and prev_updates:
                    self.container.setUpdatesEnabled(False)
                    updates_disabled = True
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

    def _create_session_row(self, display_name: str) -> dict[str, Any]:
        cell = QWidget(self.container)
        apply_transparent_surface(cell)
        cell.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        cell_layout = QVBoxLayout(cell)
        cell_layout.setContentsMargins(0, 2, 0, 2)
        cell_layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)
        name_label = QLabel(display_name, cell)
        name_label.setFont(self._strong_font)
        status_label = QLabel("等待中", cell)
        status_label.setFont(self._body_font)
        pct_label = QLabel("0%", cell)
        pct_label.setFont(self._strong_font)
        pct_label.setMinimumWidth(42)
        pct_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        top_row.addWidget(name_label)
        top_row.addWidget(status_label, 1)
        top_row.addWidget(pct_label)
        cell_layout.addLayout(top_row)

        bar_stack = QStackedWidget(cell)
        bar_stack.setFixedHeight(6)
        step_bar = ProgressBar(bar_stack)
        step_bar.setRange(0, 100)
        step_bar.setValue(0)
        bar_stack.addWidget(step_bar)
        bar_stack.setCurrentIndex(0)
        cell_layout.addWidget(bar_stack)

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
            if row is None:
                continue
            widget = row.get("widget")
            if widget is None or not isValid(widget):
                continue
            self.layout.addWidget(widget, idx // cols, idx % cols)

    def _apply_session_row_visual(
        self,
        *,
        row: dict[str, Any],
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
        pct_label: QLabel = row["pct"]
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
            if row["pct_text"] != "...":
                row["pct_text"] = "..."
                pct_label.setText("...")
            return

        if prev_mode == "loading":
            if step_busy_bar is not None and animate_progress:
                step_busy_bar.stop()
            bar_stack.setCurrentIndex(0)

        if mode == "error":
            target_pct = _resolve_step_percent(step_current, step_total)
            self._set_step_bar_value(row, target_pct if target_pct > 0 else 100, animate=False)
            if prev_mode != "error":
                step_bar.setError(True)
                row["visual_mode"] = "error"
            pct_text = f"{target_pct}%" if step_total > 0 else "异常"
            if row["pct_text"] != pct_text:
                row["pct_text"] = pct_text
                pct_label.setText(pct_text)
            return

        if mode == "paused":
            target_pct = _resolve_step_percent(step_current, step_total)
            self._set_step_bar_value(row, target_pct if target_pct > 0 else 100, animate=False)
            if prev_mode != "paused":
                step_bar.resume()
                step_bar.setPaused(True)
                row["visual_mode"] = "paused"
            pct_text = f"{target_pct}%" if step_total > 0 else "暂停"
            if row["pct_text"] != pct_text:
                row["pct_text"] = pct_text
                pct_label.setText(pct_text)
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
        pct_text = f"{target_pct}%"
        if row["pct_text"] != pct_text:
            row["pct_text"] = pct_text
            pct_label.setText(pct_text)

    @staticmethod
    def _stop_step_animation(row: dict[str, Any]) -> None:
        anim = row.get("step_anim")
        if anim is not None:
            try:
                anim.stop()
            except Exception:
                pass

    def _set_step_bar_value(
        self,
        row: dict[str, Any],
        target_value: int,
        *,
        animate: bool,
    ) -> None:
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

    def _dispose_session_widget(self, row: dict[str, Any]) -> None:
        self._stop_step_animation(row)
        busy_bar = row.get("step_busy_bar")
        if busy_bar is not None:
            try:
                busy_bar.stop()
            except Exception:
                pass
        widget = row.get("widget")
        if widget is None:
            return
        try:
            if not isValid(widget):
                return
            self.layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        except Exception:
            pass
