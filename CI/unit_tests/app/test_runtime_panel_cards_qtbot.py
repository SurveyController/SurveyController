from __future__ import annotations

from PySide6.QtCore import QDateTime
from qfluentwidgets import FluentIcon

from software.ui.pages.workbench.runtime_panel.datetime_window_card import (
    AnswerDateTimeWindowSettingCard,
)
from software.ui.pages.workbench.runtime_panel.duration_cards import DurationTimePicker


def test_duration_picker_accepts_formatted_confirmed_values(qtbot) -> None:
    picker = DurationTimePicker(max_seconds=300)
    qtbot.addWidget(picker)
    with qtbot.waitSignal(picker.timeChanged):
        picker._onConfirmed(["2 分", "30 秒"])
    assert picker.getDurationSeconds() == 150


def test_answer_datetime_window_card_provider_values_and_clamp(monkeypatch, qtbot) -> None:
    card = AnswerDateTimeWindowSettingCard(FluentIcon.HISTORY, "标题", "说明", max_seconds=300)
    qtbot.addWidget(card)
    card.set_provider("wjx")
    assert card._input_container.isEnabled() is False
    card.set_provider("credamo")
    assert card._input_container.isEnabled() is True

    window = ("2026-02-10 09:00:00", "2026-02-10 10:00:00")
    card.setDateTimeWindow(window)
    assert card.getDateTimeWindow() == window

    fake_now = QDateTime.fromString("2026-02-10 09:15:00", "yyyy-MM-dd HH:mm:ss")
    monkeypatch.setattr(AnswerDateTimeWindowSettingCard, "_now", staticmethod(lambda: fake_now))
    card.setDateTimeWindow(("2026-02-10 10:00:00", "2026-02-11 08:00:00"))
    assert card.getDateTimeWindow() == ("2026-02-10 09:15:00", "2026-02-10 08:00:00")
