from __future__ import annotations

from PySide6.QtCore import QDate, QDateTime, Qt, QTime, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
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
from software.ui.pages.workbench.shared.layout_helpers import (
    block_signals,
    hbox,
    make_label,
    vbox,
)
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity


class AnswerDateTimeWindowSettingCard(OptionsSettingCard):
    CREDAMO_BADGE_COLOR = "#1f4f99"

    datetimeWindowChanged = Signal(tuple)

    def __init__(self, icon, title, content, max_seconds: int | None = 30 * 60, parent=None):
        self.max_seconds = None if max_seconds is None else max(0, int(max_seconds))
        self._datetime_window = ("", "")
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
        self.startDatePicker = ZhDatePicker(self._input_container)
        self.startTimePicker = ZhHourMinuteTimePicker(self._input_container)
        self.endDatePicker = ZhDatePicker(self._input_container)
        self.endTimePicker = ZhHourMinuteTimePicker(self._input_container)
        self._date_time_controls = (
            self.startDatePicker,
            self.startTimePicker,
            self.endDatePicker,
            self.endTimePicker,
        )
        for picker in self._date_time_controls:
            picker.setFixedWidth(160)

        self._limit_date_picker_to_now(self.startDatePicker)
        self._limit_date_picker_to_now(self.endDatePicker)
        self.inputEdit = self.startDatePicker
        self._start_row = self._build_datetime_row(
            "开始时间", self.startDatePicker, self.startTimePicker
        )
        self._end_row = self._build_datetime_row("结束时间", self.endDatePicker, self.endTimePicker)
        vbox(self._input_container, margins=0, spacing=10, items=(self._start_row, self._end_row))
        self.viewLayout.addWidget(self._input_container)
        self._adjustViewSize()

        for control in self._date_time_controls:
            sig = control.dateChanged if isinstance(control, ZhDatePicker) else control.timeChanged
            sig.connect(self._on_datetime_window_changed)

        self._clear_datetime_window()
        self.set_provider("wjx")

    def _install_credamo_badge(self) -> None:
        title_label = getattr(self.card, "titleLabel", None)
        title_layout = getattr(self.card, "vBoxLayout", None)
        if title_label is None or title_layout is None:
            return
        title_layout.removeWidget(title_label)
        title_row = QWidget(self.card)
        self.credamo_badge = InfoBadge.custom(
            "见数",
            QColor(self.CREDAMO_BADGE_COLOR),
            QColor(self.CREDAMO_BADGE_COLOR),
            parent=title_row,
        )
        self.credamo_badge.setObjectName("credamoBadge")
        self.credamo_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        align_v = Qt.AlignmentFlag.AlignVCenter
        hbox(
            title_row,
            margins=0,
            spacing=8,
            items=((title_label, 0, align_v), (self.credamo_badge, 0, align_v), None),
        )
        title_layout.insertWidget(0, title_row, 0, Qt.AlignmentFlag.AlignLeft)

    def _build_datetime_row(
        self,
        label_text: str,
        date_picker: ZhDatePicker,
        time_picker: ZhHourMinuteTimePicker,
    ):
        label = make_label(label_text, self._input_container, fixed_width=72)
        apply_muted_text_color(label)
        return hbox(margins=0, spacing=8, items=(label, None, date_picker, time_picker))

    @staticmethod
    def _now() -> QDateTime:
        return QDateTime.currentDateTime()

    def _limit_date_picker_to_now(self, picker: ZhDatePicker) -> None:
        now = self._now().date()
        picker.setColumnItems(picker.yearIndex, range(now.year() - 100, now.year() + 1))
        if picker.getDate().isValid() and picker.getDate() > now:
            picker.setDate(now)

    def _clamp_time_picker_to_now(
        self, date_picker: ZhDatePicker, time_picker: ZhHourMinuteTimePicker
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
        max_time = QTime(now.time().hour(), now.time().minute(), 0)
        selected_time = time_picker.getTime()
        if not selected_time.isValid() or selected_time > max_time:
            time_picker.setTime(max_time)

    def _apply_future_limit(self) -> None:
        for dp, tp in (
            (self.startDatePicker, self.startTimePicker),
            (self.endDatePicker, self.endTimePicker),
        ):
            self._limit_date_picker_to_now(dp)
            self._clamp_time_picker_to_now(dp, tp)

    def _clear_datetime_window(self) -> None:
        self._datetime_window = ("", "")
        with block_signals(*self._date_time_controls):
            for ctrl in self._date_time_controls:
                ctrl.setProperty("_has_value", False)

    def _compose_datetime_window(self) -> tuple[str, str]:
        if not all(bool(control.property("_has_value")) for control in self._date_time_controls):
            return "", ""
        parts = []
        for dp, tp in (
            (self.startDatePicker, self.startTimePicker),
            (self.endDatePicker, self.endTimePicker),
        ):
            dt = parse_answer_datetime_string(
                f"{dp.getDate().toString('yyyy-MM-dd')} {tp.getTime().toString('HH:mm')}:00"
            )
            parts.append(format_answer_datetime_string(dt))
        return parts[0], parts[1]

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

    @staticmethod
    def _apply_picker_pair(dp: ZhDatePicker, tp: ZhHourMinuteTimePicker, dt) -> None:
        has_val = dt is not None
        if has_val:
            dp.setDate(QDate(dt.year, dt.month, dt.day))
            tp.setTime(QTime(dt.hour, dt.minute, dt.second))
        dp.setProperty("_has_value", has_val)
        tp.setProperty("_has_value", has_val)

    def setDateTimeWindow(self, window: tuple[str, str]) -> None:
        start_text, end_text = window
        previous = self._datetime_window
        with block_signals(*self._date_time_controls):
            self._apply_picker_pair(
                self.startDatePicker,
                self.startTimePicker,
                parse_answer_datetime_string(start_text),
            )
            self._apply_picker_pair(
                self.endDatePicker,
                self.endTimePicker,
                parse_answer_datetime_string(end_text),
            )
        self._apply_future_limit()
        self._datetime_window = (*self._compose_datetime_window(),)
        if self._datetime_window != previous:
            self.datetimeWindowChanged.emit(self._datetime_window)

    def set_provider(self, provider: str) -> bool:
        enabled = supports_answer_datetime_window(provider)
        set_widget_enabled_with_opacity(self._input_container, enabled)
        self._set_card_content(
            self._base_content if enabled else f"{self._base_content}（仅见数可用）"
        )
        return enabled

    def _set_card_content(self, content: str) -> None:
        label = getattr(self, "contentLabel", None)
        if label is not None:
            label.setText(content)
            label.setVisible(bool(content))
