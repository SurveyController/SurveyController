from __future__ import annotations

from typing import Any

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ProgressBar, StrongBodyLabel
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

    def update(self, payload: dict[str, Any], *, default_paused: bool) -> None:
        data = payload or {}
        raw_rows = list(data.get("threads") or [])
        global_paused = bool(data.get("paused", default_paused))
        seen_names: list[str] = []
        seen_set: set[str] = set()

        for index, item in enumerate(raw_rows):
            if not isinstance(item, dict):
                continue
            thread_name = str(item.get("thread_name") or f"Slot-{index + 1}").strip()
            if not thread_name or thread_name in seen_set:
                continue
            seen_names.append(thread_name)
            seen_set.add(thread_name)
            display_name = _format_session_name(
                thread_name,
                str(item.get("thread_display_name") or ""),
            )
            row = self.rows.get(thread_name)
            if row is None:
                row = self._create_session_row(display_name)
                self.rows[thread_name] = row
            elif row["name"].text() != display_name:
                row["name"].setText(display_name)

            status_text = str(item.get("status_text") or "等待中").strip() or "等待中"
            step_current = max(0, int(item.get("step_current") or 0))
            step_total = max(0, int(item.get("step_total") or 0))
            item_running = bool(item.get("running", False))
            progress_kind = str(item.get("progress_kind") or "")

            if row["status"].text() != status_text:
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
            )

        stale = [name for name in self.rows if name not in seen_set]
        for name in stale:
            row = self.rows.pop(name, None)
            if row is not None:
                self._dispose_session_widget(row)

        if seen_names != self.order:
            self.order = seen_names
            self._relayout()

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
        name_label = StrongBodyLabel(display_name, cell)
        status_label = BodyLabel("等待中", cell)
        pct_label = StrongBodyLabel("0%", cell)
        pct_label.setMinimumWidth(42)
        pct_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        top_row.addWidget(name_label)
        top_row.addWidget(status_label, 1)
        top_row.addWidget(pct_label)
        cell_layout.addLayout(top_row)

        step_bar = ProgressBar(cell)
        step_bar.setRange(0, 100)
        step_bar.setValue(0)
        step_busy_bar = IndeterminateProgressBar(start=True, parent=cell)
        step_busy_bar.stop()
        step_busy_bar.hide()

        cell_layout.addWidget(step_bar)
        cell_layout.addWidget(step_busy_bar)

        anim = QPropertyAnimation(step_bar, QByteArray(b"value"), cell)
        anim.setDuration(_STEP_ANIMATION_MS)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        return {
            "widget": cell,
            "name": name_label,
            "status": status_label,
            "pct": pct_label,
            "step_bar": step_bar,
            "step_busy_bar": step_busy_bar,
            "step_anim": anim,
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
    ) -> None:
        step_bar: ProgressBar = row["step_bar"]
        step_busy_bar: IndeterminateProgressBar = row["step_busy_bar"]
        pct_label: StrongBodyLabel = row["pct"]

        if mode == "loading":
            self._stop_step_animation(row)
            step_bar.hide()
            step_busy_bar.show()
            step_busy_bar.start()
            if pct_label.text() != "...":
                pct_label.setText("...")
            return

        step_busy_bar.stop()
        step_busy_bar.hide()
        step_bar.show()

        if mode == "error":
            target_pct = _resolve_step_percent(step_current, step_total)
            self._set_step_bar_value(row, target_pct if target_pct > 0 else 100, animate=False)
            step_bar.setError(True)
            pct_text = f"{target_pct}%" if step_total > 0 else "异常"
            if pct_label.text() != pct_text:
                pct_label.setText(pct_text)
            return

        if mode == "paused":
            target_pct = _resolve_step_percent(step_current, step_total)
            self._set_step_bar_value(row, target_pct if target_pct > 0 else 100, animate=False)
            step_bar.resume()
            step_bar.setPaused(True)
            pct_text = f"{target_pct}%" if step_total > 0 else "暂停"
            if pct_label.text() != pct_text:
                pct_label.setText(pct_text)
            return

        step_bar.resume()
        target_pct = (
            100
            if (not item_running and status_text == "已完成")
            else _resolve_step_percent(step_current, step_total)
        )
        self._set_step_bar_value(row, target_pct, animate=True)
        pct_text = f"{target_pct}%"
        if pct_label.text() != pct_text:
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
        anim: QPropertyAnimation | None = row.get("step_anim")
        normalized = max(0, min(100, int(target_value)))
        current_value = int(step_bar.value())
        if current_value == normalized:
            return
        if not animate or anim is None:
            self._stop_step_animation(row)
            step_bar.setValue(normalized)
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
