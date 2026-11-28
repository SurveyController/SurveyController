from __future__ import annotations

from PySide6.QtCore import QTime
from qfluentwidgets.components.date_time.picker_base import DigitFormatter, PickerColumnFormatter
from qfluentwidgets.components.date_time.time_picker import MiniuteFormatter, TimePickerBase


class DurationMinuteFormatter(PickerColumnFormatter):
    def encode(self, value):
        text = str(value or "").strip()
        if text.endswith("分"):
            return text
        return f"{int(text or 0)} 分"

    def decode(self, value: str):
        return str(value).replace("分", "").strip() or "0"


class DurationSecondFormatter(DigitFormatter):
    def encode(self, value):
        text = str(value or "").strip()
        if text.endswith("秒"):
            return text
        return f"{int(text or 0):02d} 秒"

    def decode(self, value: str):
        return int(str(value).replace("秒", "").strip() or 0)


class DurationTimePicker(TimePickerBase):
    def __init__(self, parent=None, max_seconds: int = 86399, column_width: int = 120):
        super().__init__(parent=parent, showSeconds=True)
        self.max_seconds = max(0, int(max_seconds or 0))
        self._duration_seconds = 0
        minute_max = max(0, self.max_seconds // 60)
        width = max(60, int(column_width))
        self.addColumn("分钟", range(0, minute_max + 1), width, formatter=DurationMinuteFormatter())
        self.addColumn("秒", range(0, 60), width, formatter=DurationSecondFormatter())

    def getDurationSeconds(self) -> int:
        return self._duration_seconds

    def setDurationSeconds(self, seconds: int) -> None:
        normalized = max(0, min(int(seconds or 0), self.max_seconds))
        self._duration_seconds = normalized
        minutes, remainder_seconds = divmod(normalized, 60)
        hours, remainder_minutes = divmod(minutes, 60)
        self._time = QTime(hours, remainder_minutes, remainder_seconds)
        self.setColumnValue(0, minutes)
        self.setColumnValue(1, remainder_seconds)

    def getTime(self):
        return self._time

    def setTime(self, time: QTime):
        if not isinstance(time, QTime) or not time.isValid():
            self.setDurationSeconds(0)
            return
        self.setDurationSeconds(time.hour() * 3600 + time.minute() * 60 + time.second())

    def _onConfirmed(self, value: list):
        super()._onConfirmed(value)
        if len(value) < 2:
            return
        minutes = self.decodeValue(0, value[0])
        seconds = self.decodeValue(1, value[1])
        duration_seconds = int(minutes) * 60 + int(seconds)
        previous = self._duration_seconds
        self.setDurationSeconds(duration_seconds)
        if self._duration_seconds != previous:
            self.timeChanged.emit(self._time)


class ZhHourMinuteTimePicker(TimePickerBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent, showSeconds=False)
        self.addColumn("时", range(0, 24), 80, formatter=DigitFormatter())
        self.addColumn("分", range(0, 60), 80, formatter=MiniuteFormatter())

    def setTime(self, time: QTime):
        if not isinstance(time, QTime) or not time.isValid() or time.isNull():
            return
        self._time = QTime(time.hour(), time.minute(), 0)
        self.setColumnValue(0, self._time.hour())
        self.setColumnValue(1, self._time.minute())

    def _onConfirmed(self, value: list):
        super()._onConfirmed(value)
        if len(value) < 2:
            return
        hour = int(self.decodeValue(0, value[0]))
        minute = int(self.decodeValue(1, value[1]))
        time = QTime(hour, minute, 0)
        old_time = self._time
        self.setTime(time)
        if old_time != self._time:
            self.timeChanged.emit(self._time)

    def panelInitialValue(self):
        if any(self.value()):
            return self.value()
        time = QTime.currentTime()
        return [
            self.encodeValue(0, time.hour()),
            self.encodeValue(1, time.minute()),
        ]
