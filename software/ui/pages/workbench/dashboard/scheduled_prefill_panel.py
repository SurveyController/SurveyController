from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    TableWidget,
)

from software.application.scheduled_submit_service import format_countdown
from software.core.scheduled_prefill import (
    DEFAULT_SCHEDULED_PREFILL_RULES,
    normalize_scheduled_prefill_rules,
)
from software.ui.helpers.theme_style import apply_transparent_surface

_BEIJING_TIME = timezone(timedelta(hours=8))


class ScheduledPrefillPanel(QWidget):
    """问卷星未到开放时间时的定时预填与自动抢填配置面板。"""

    backRequested = Signal()
    autoOpenReached = Signal()
    startRequested = Signal()
    rulesChanged = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._url = ""
        self._survey_title = ""
        self._opens_at: datetime | None = None
        self._opens_at_iso = ""
        self._server_offset_seconds = 0.0
        self._syncing_table = False
        self._auto_open_triggered = False
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()

        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._refresh_countdown)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 16)
        root.setSpacing(12)

        header_card = CardWidget(self)
        header_layout = QHBoxLayout(header_card)
        header_layout.setContentsMargins(18, 12, 18, 12)
        header_layout.setSpacing(16)

        self.opens_at_label = StrongBodyLabel("预计开放时间：--", header_card)
        header_layout.addWidget(self.opens_at_label)
        header_layout.addStretch(1)

        self.countdown_label = BodyLabel("距离开放：--:--", header_card)
        header_layout.addWidget(self.countdown_label)
        root.addWidget(header_card)

        rules_card = CardWidget(self)
        rules_layout = QVBoxLayout(rules_card)
        rules_layout.setContentsMargins(16, 12, 16, 14)
        rules_layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(8)
        toolbar.addWidget(StrongBodyLabel("预填题目与答案规则", rules_card))
        toolbar.addStretch(1)

        self.add_row_btn = PushButton(FluentIcon.ADD, "添加题目", rules_card)
        self.load_template_btn = PushButton(FluentIcon.DOCUMENT, "载入常用模板", rules_card)
        self.remove_row_btn = PushButton(FluentIcon.DELETE, "删除选中", rules_card)
        self.clear_btn = PushButton("清空", rules_card)
        toolbar.addWidget(self.add_row_btn)
        toolbar.addWidget(self.load_template_btn)
        toolbar.addWidget(self.remove_row_btn)
        toolbar.addWidget(self.clear_btn)
        rules_layout.addLayout(toolbar)

        self.rules_table = TableWidget(rules_card)
        self.rules_table.setColumnCount(2)
        self.rules_table.setHorizontalHeaderLabels(["题目关键词", "预填答案"])
        self.rules_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rules_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rules_table.verticalHeader().setVisible(False)
        header = self.rules_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.rules_table.setColumnWidth(0, 260)
        rules_layout.addWidget(self.rules_table, 1)

        root.addWidget(rules_card, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(10)

        self.back_btn = PushButton(FluentIcon.RETURN, "返回链接页", self)
        self.back_btn.setFixedHeight(38)
        footer.addWidget(self.back_btn)

        footer.addStretch(1)

        self.start_btn = PrimaryPushButton(FluentIcon.RIGHT_ARROW, "下一步：运行设置", self)
        self.start_btn.setFixedHeight(38)
        footer.addWidget(self.start_btn)
        root.addLayout(footer)

    def _bind_events(self) -> None:
        self.add_row_btn.clicked.connect(self._on_add_row)
        self.load_template_btn.clicked.connect(self.load_default_template)
        self.remove_row_btn.clicked.connect(self._on_remove_selected_row)
        self.clear_btn.clicked.connect(self._on_clear_rows)
        self.rules_table.itemChanged.connect(self._on_table_item_changed)
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.start_btn.clicked.connect(self.startRequested.emit)

    def set_scheduled_context(
        self,
        *,
        url: str,
        title: str,
        opens_at_iso: str,
        server_offset_seconds: float,
        rules: list[dict[str, str]] | None = None,
    ) -> None:
        self._url = str(url or "").strip()
        self._survey_title = str(title or "").strip()
        self._opens_at_iso = str(opens_at_iso or "").strip()
        self._server_offset_seconds = float(server_offset_seconds or 0.0)
        self._opens_at = self._parse_opens_at(self._opens_at_iso)
        self._auto_open_triggered = False

        if self._opens_at is not None:
            formatted = self._opens_at.astimezone(_BEIJING_TIME).strftime("%Y-%m-%d %H:%M:%S")
            self.opens_at_label.setText(f"预计开放时间：{formatted}")
        else:
            self.opens_at_label.setText("预计开放时间：--")
        self._refresh_countdown()
        if not self._countdown_timer.isActive():
            self._countdown_timer.start()

        if rules is not None:
            if rules:
                self.set_rules(rules)
            elif self.rules_table.rowCount() == 0:
                self.load_default_template(emit_signal=False)

    def stop_countdown(self) -> None:
        if self._countdown_timer.isActive():
            self._countdown_timer.stop()

    def get_scheduled_context(self) -> dict[str, Any]:
        return {
            "url": self._url,
            "title": self._survey_title,
            "opens_at": self._opens_at_iso,
            "server_offset_seconds": self._server_offset_seconds,
            "rules": self.get_rules(),
        }

    def set_rules(
        self,
        rules: list[dict[str, str]],
        *,
        emit_signal: bool = False,
    ) -> None:
        normalized = normalize_scheduled_prefill_rules(rules)
        self._syncing_table = True
        try:
            self.rules_table.setRowCount(0)
            for item in normalized:
                self._append_row(item["keyword"], item["answer"])
        finally:
            self._syncing_table = False
        if emit_signal:
            self.rulesChanged.emit(self.get_rules())

    def get_rules(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for row_idx in range(self.rules_table.rowCount()):
            kw_item = self.rules_table.item(row_idx, 0)
            ans_item = self.rules_table.item(row_idx, 1)
            keyword = str(kw_item.text() if kw_item is not None else "").strip()
            answer = str(ans_item.text() if ans_item is not None else "").strip()
            if keyword or answer:
                rows.append({"keyword": keyword, "answer": answer})
        return rows

    def load_default_template(self, *, emit_signal: bool = True) -> None:
        existing = self.get_rules()
        existing_keywords = {item["keyword"] for item in existing}
        merged = list(existing)
        merged.extend(
            dict(item)
            for item in DEFAULT_SCHEDULED_PREFILL_RULES
            if item["keyword"] not in existing_keywords
        )
        self.set_rules(merged, emit_signal=emit_signal)

    def _append_row(self, keyword: str = "", answer: str = "") -> int:
        row_idx = self.rules_table.rowCount()
        self.rules_table.insertRow(row_idx)
        self.rules_table.setItem(row_idx, 0, QTableWidgetItem(str(keyword or "")))
        self.rules_table.setItem(row_idx, 1, QTableWidgetItem(str(answer or "")))
        return row_idx

    def _on_add_row(self) -> None:
        self._syncing_table = True
        try:
            row_idx = self._append_row("", "")
        finally:
            self._syncing_table = False
        self.rules_table.setCurrentCell(row_idx, 0)
        item = self.rules_table.item(row_idx, 0)
        if item is not None:
            self.rules_table.editItem(item)
        self.rulesChanged.emit(self.get_rules())

    def _on_remove_selected_row(self) -> None:
        row_idx = self.rules_table.currentRow()
        if row_idx < 0:
            return
        self._syncing_table = True
        try:
            self.rules_table.removeRow(row_idx)
        finally:
            self._syncing_table = False
        self.rulesChanged.emit(self.get_rules())

    def _on_clear_rows(self) -> None:
        self._syncing_table = True
        try:
            self.rules_table.setRowCount(0)
        finally:
            self._syncing_table = False
        self.rulesChanged.emit([])

    def _on_table_item_changed(self, _item: QTableWidgetItem) -> None:
        if self._syncing_table:
            return
        self.rulesChanged.emit(self.get_rules())

    def _refresh_countdown(self) -> None:
        if self._opens_at is None:
            self.countdown_label.setText("距离开放：--:--")
            return
        estimated_now = datetime.now(_BEIJING_TIME) + timedelta(seconds=self._server_offset_seconds)
        remaining = (self._opens_at - estimated_now).total_seconds()
        if remaining <= 0:
            self.countdown_label.setText("距离开放：00:00")
            if not self._auto_open_triggered:
                self._auto_open_triggered = True
                self.stop_countdown()
                self.autoOpenReached.emit()
            return
        self.countdown_label.setText(f"距离开放：{format_countdown(remaining)}")

    @staticmethod
    def _parse_opens_at(raw: str) -> datetime | None:
        text = str(raw or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=_BEIJING_TIME)


__all__ = ["ScheduledPrefillPanel"]
