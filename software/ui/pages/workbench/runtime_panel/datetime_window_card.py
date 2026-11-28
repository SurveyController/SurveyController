from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QDate, QDateTime, QTime, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    InfoBadge,
    OptionsConfigItem,
    OptionsSettingCard,
    OptionsValidator,
    ZhDatePicker,
)

from software.core.config.answer_datetime_window import (
    format_answer_datetime_string,
    parse_answer_datetime_string,
)
from software.providers.common import supports_answer_datetime_window
from software.ui.helpers.theme_style import apply_muted_text_color
from software.ui.pages.workbench.runtime_panel.duration_cards import ZhHourMinuteTimePicker
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity


class AnswerDateTimeWindowSettingCard(OptionsSettingCard):
    CREDAMO_BADGE_COLOR = "#1f4f99"

    datetimeWindowChanged = Signal(tuple)

    def __init__(self, icon, title, content, max_seconds: Optional[int] = 30 * 60, parent=None):
        self.max_seconds = None if max_seconds is None else max(0, int(max_seconds))
        self._datetime_window = ("", "")
        self._enabled_for_provider = False
        self._base_content = str(content or "")
        config_item = OptionsConfigItem(
            "RuntimeAnswerDateTimeWindow",
            str(title or "AnswerDateTimeWindow"),
            "custom",
            OptionsValidator(["custom"]),
        )
        super().__init__(config_item, icon, title, content, texts=["自定义"], parent=parent)
        self._install_credamo_badge()

        self.setExpand(True)
        self.choiceLabel.hide()
        self.choiceLabel.setFixedWidth(0)
        for button in self.buttonGroup.buttons():
            button.hide()
        self.viewLayout.setSpacing(12)
        self.viewLayout.setContentsMargins(48, 12, 48, 16)

        self._input_container = QWidget(self.view)
        input_layout = QVBoxLayout(self._input_container)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.setSpacing(10)

        self.startDatePicker = ZhDatePicker(self._input_container)
        self.startTimePicker = ZhHourMinuteTimePicker(self._input_container)
        self.endDatePicker = ZhDatePicker(self._input_container)
        self.endTimePicker = ZhHourMinuteTimePicker(self._input_container)

        for picker in (
            self.startDatePicker,
            self.endDatePicker,
            self.startTimePicker,
            self.endTimePicker,
        ):
            picker.setFixedWidth(160)

        self._limit_date_picker_to_now(self.startDatePicker)
        self._limit_date_picker_to_now(self.endDatePicker)
        self.inputEdit = self.startDatePicker
        self._start_row = self._build_datetime_row(
            "开始时间",
            self.startDatePicker,
            self.startTimePicker,
        )
        self._end_row = self._build_datetime_row(
            "结束时间",
            self.endDatePicker,
            self.endTimePicker,
        )
        input_layout.addLayout(self._start_row)
        input_layout.addLayout(self._end_row)
        self.viewLayout.addWidget(self._input_container)
        self._adjustViewSize()

        self._date_time_controls = (
            self.startDatePicker,
            self.startTimePicker,
            self.endDatePicker,
            self.endTimePicker,
        )
        for control in self._date_time_controls:
            control.dateChanged.connect(self._on_datetime_window_changed) if isinstance(
                control, ZhDatePicker
            ) else control.timeChanged.connect(self._on_datetime_window_changed)

        self._clear_datetime_window()
        self.set_provider("wjx")

    def _install_credamo_badge(self) -> None:
        title_label = getattr(self.card, "titleLabel", None)
        title_layout = getattr(self.card, "vBoxLayout", None)
        if title_label is None or title_layout is None:
            return

        title_layout.removeWidget(title_label)
        title_row = QWidget(self.card)
        title_row_layout = QHBoxLayout(title_row)
        title_row_layout.setContentsMargins(0, 0, 0, 0)
        title_row_layout.setSpacing(8)
        title_row_layout.addWidget(title_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.credamo_badge = InfoBadge.custom(
            "见数",
            QColor(self.CREDAMO_BADGE_COLOR),
            QColor(self.CREDAMO_BADGE_COLOR),
            parent=title_row,
        )
        self.credamo_badge.setObjectName("credamoBadge")
        self.credamo_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row_layout.addWidget(self.credamo_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row_layout.addStretch(1)
        title_layout.insertWidget(0, title_row, 0, Qt.AlignmentFlag.AlignLeft)

    def _build_datetime_row(
        self,
        label_text: str,
        date_picker: ZhDatePicker,
        time_picker: ZhHourMinuteTimePicker,
    ):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        label = BodyLabel(label_text, self._input_container)
        label.setFixedWidth(72)
        apply_muted_text_color(label)
        row.addWidget(label)
        row.addStretch(1)
        row.addWidget(date_picker)
        row.addWidget(time_picker)
        return row

    @staticmethod
    def _now() -> QDateTime:
        return QDateTime.currentDateTime()

    def _limit_date_picker_to_now(self, picker: ZhDatePicker) -> None:
        now = self._now().date()
        current_year = now.year()
        picker.setColumnItems(picker.yearIndex, range(current_year - 100, current_year + 1))
        if picker.getDate().isValid() and picker.getDate() > now:
            picker.setDate(now)

    def _clamp_time_picker_to_now(
        self,
        date_picker: ZhDatePicker,
        time_picker: ZhHourMinuteTimePicker,
    ) -> None:
        now = self._now()
        selected_date = date_picker.getDate()
        if not selected_date.isValid():
            return
        if selected_date > now.date():
            date_picker.setDate(now.date())
            selected_date = now.date()
        if selected_date != now.date():
            return
        selected_time = time_picker.getTime()
        max_time = QTime(now.time().hour(), now.time().minute(), 0)
        if not selected_time.isValid() or selected_time > max_time:
            time_picker.setTime(max_time)

    def _apply_future_limit(self) -> None:
        self._limit_date_picker_to_now(self.startDatePicker)
        self._limit_date_picker_to_now(self.endDatePicker)
        self._clamp_time_picker_to_now(self.startDatePicker, self.startTimePicker)
        self._clamp_time_picker_to_now(self.endDatePicker, self.endTimePicker)

    def _clear_datetime_window(self) -> None:
        self._datetime_window = ("", "")
        self.startDatePicker.blockSignals(True)
        self.startTimePicker.blockSignals(True)
        self.endDatePicker.blockSignals(True)
        self.endTimePicker.blockSignals(True)
        try:
            self.startDatePicker.setProperty("_has_value", False)
            self.endDatePicker.setProperty("_has_value", False)
            self.startTimePicker.setProperty("_has_value", False)
            self.endTimePicker.setProperty("_has_value", False)
        finally:
            self.startDatePicker.blockSignals(False)
            self.startTimePicker.blockSignals(False)
            self.endDatePicker.blockSignals(False)
            self.endTimePicker.blockSignals(False)

    def _compose_datetime_window(self) -> tuple[str, str]:
        if not all(bool(control.property("_has_value")) for control in self._date_time_controls):
            return "", ""
        start_dt = parse_answer_datetime_string(
            f"{self.startDatePicker.getDate().toString('yyyy-MM-dd')} "
            f"{self.startTimePicker.getTime().toString('HH:mm')}:00"
        )
        end_dt = parse_answer_datetime_string(
            f"{self.endDatePicker.getDate().toString('yyyy-MM-dd')} "
            f"{self.endTimePicker.getTime().toString('HH:mm')}:00"
        )
        return (
            format_answer_datetime_string(start_dt),
            format_answer_datetime_string(end_dt),
        )

    def _on_datetime_window_changed(self, _value):
        sender = self.sender()
        if sender is not None:
            sender.setProperty("_has_value", True)
        self._apply_future_limit()
        normalized = self._compose_datetime_window()
        if normalized != self._datetime_window:
            self._datetime_window = normalized
            self.datetimeWindowChanged.emit(normalized)

    def getDateTimeWindow(self) -> tuple[str, str]:
        return self._datetime_window

    def setDateTimeWindow(self, window: tuple[str, str]) -> None:
        start_text, end_text = window
        start_dt = parse_answer_datetime_string(start_text)
        end_dt = parse_answer_datetime_string(end_text)
        previous = self._datetime_window
        self.startDatePicker.blockSignals(True)
        self.startTimePicker.blockSignals(True)
        self.endDatePicker.blockSignals(True)
        self.endTimePicker.blockSignals(True)
        try:
            if start_dt is not None:
                self.startDatePicker.setDate(QDate(start_dt.year, start_dt.month, start_dt.day))
                self.startTimePicker.setTime(QTime(start_dt.hour, start_dt.minute, start_dt.second))
                self.startDatePicker.setProperty("_has_value", True)
                self.startTimePicker.setProperty("_has_value", True)
            else:
                self.startDatePicker.setProperty("_has_value", False)
                self.startTimePicker.setProperty("_has_value", False)
            if end_dt is not None:
                self.endDatePicker.setDate(QDate(end_dt.year, end_dt.month, end_dt.day))
                self.endTimePicker.setTime(QTime(end_dt.hour, end_dt.minute, end_dt.second))
                self.endDatePicker.setProperty("_has_value", True)
                self.endTimePicker.setProperty("_has_value", True)
            else:
                self.endDatePicker.setProperty("_has_value", False)
                self.endTimePicker.setProperty("_has_value", False)
        finally:
            self.startDatePicker.blockSignals(False)
            self.startTimePicker.blockSignals(False)
            self.endDatePicker.blockSignals(False)
            self.endTimePicker.blockSignals(False)
        self._apply_future_limit()
        self._datetime_window = (*self._compose_datetime_window(),)
        if self._datetime_window != previous:
            self.datetimeWindowChanged.emit(self._datetime_window)

    def set_provider(self, provider: str) -> None:
        enabled = supports_answer_datetime_window(provider)
        self._enabled_for_provider = enabled
        set_widget_enabled_with_opacity(self._input_container, enabled)
        if enabled:
            self._set_card_content(self._base_content)
            return
        self._set_card_content(f"{self._base_content}（仅见数可用）")

    def _set_card_content(self, content: str) -> None:
        label = getattr(self, "contentLabel", None)
        if label is not None:
            label.setText(content)
            label.setVisible(bool(content))
