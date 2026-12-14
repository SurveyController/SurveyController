from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

from PySide6.QtWidgets import QWidget
from qfluentwidgets import IndeterminateProgressRing, InfoBarPosition

from software.logging.log_utils import log_suppressed_exception
from software.ui.helpers.message_bar import (
    InfoBar,
    replace_message_bar,
    reposition_message_bar,
    show_message_bar,
)


@dataclass
class RunFeedbackState:
    progress_infobar: InfoBar | None = None
    completion_notified: bool = False
    last_progress: int = 0


class RunFeedbackOwner(Protocol):
    _run_feedback: RunFeedbackState | None
    _progress_infobar: InfoBar | None
    _completion_notified: bool
    _last_progress: int

    def window(self) -> QWidget: ...


def init_run_feedback_state(owner: RunFeedbackOwner) -> None:
    owner._run_feedback = RunFeedbackState()
    owner._progress_infobar = None
    owner._completion_notified = False
    owner._last_progress = 0


def _state(owner: RunFeedbackOwner) -> RunFeedbackState:
    state = owner._run_feedback
    if state is None:
        state = RunFeedbackState()
        owner._run_feedback = state
    return state


def feedback_progress_infobar(owner: RunFeedbackOwner) -> InfoBar | None:
    return _state(owner).progress_infobar


def set_feedback_progress_infobar(owner: RunFeedbackOwner, infobar: InfoBar | None) -> None:
    _state(owner).progress_infobar = infobar
    owner._progress_infobar = infobar


def replace_feedback_progress_infobar(owner: RunFeedbackOwner) -> None:
    current = feedback_progress_infobar(owner)
    try:
        replace_message_bar(current)
    except Exception as exc:
        log_suppressed_exception(
            "_toast: replace_message_bar(self._progress_infobar)",
            exc,
            level=logging.WARNING,
        )
    set_feedback_progress_infobar(owner, None)


def show_feedback_toast(
    owner: RunFeedbackOwner,
    text: str,
    *,
    level: str = "info",
    duration: int = 2000,
    show_progress: bool = False,
    title: str = "",
    reposition: bool = False,
) -> InfoBar | None:
    replace_feedback_progress_infobar(owner)
    parent = owner.window() or owner
    if show_progress:
        infobar = show_message_bar(
            parent=parent,
            title=title,
            message=text,
            level=level.lower(),
            position=InfoBarPosition.TOP,
            duration=duration,
        )
        spinner = IndeterminateProgressRing()
        spinner.setFixedSize(20, 20)
        spinner.setStrokeWidth(3)
        infobar.addWidget(spinner)
        if reposition:
            reposition_message_bar(infobar)
        set_feedback_progress_infobar(owner, infobar)
        return infobar

    kind = level.lower()
    if kind == "success":
        InfoBar.success("", text, parent=parent, position=InfoBarPosition.TOP, duration=duration)
    elif kind == "warning":
        InfoBar.warning("", text, parent=parent, position=InfoBarPosition.TOP, duration=duration)
    elif kind == "error":
        InfoBar.error("", text, parent=parent, position=InfoBarPosition.TOP, duration=duration)
    else:
        InfoBar.info("", text, parent=parent, position=InfoBarPosition.TOP, duration=duration)
    return None


def get_completion_notified(owner: RunFeedbackOwner) -> bool:
    return bool(_state(owner).completion_notified)


def set_completion_notified(owner: RunFeedbackOwner, value: bool) -> None:
    _state(owner).completion_notified = bool(value)
    owner._completion_notified = bool(value)


def get_last_progress(owner: RunFeedbackOwner) -> int:
    return int(_state(owner).last_progress or 0)


def set_last_progress(owner: RunFeedbackOwner, value: int) -> None:
    _state(owner).last_progress = int(value or 0)
    owner._last_progress = int(value or 0)
