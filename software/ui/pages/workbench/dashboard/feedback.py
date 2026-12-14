from __future__ import annotations

from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.shared.run_feedback import RunFeedbackOwner, show_feedback_toast


def dashboard_toast(
    page: RunFeedbackOwner,
    text: str,
    *,
    level: str = "info",
    duration: int = 2000,
    show_progress: bool = False,
) -> InfoBar | None:
    return show_feedback_toast(
        page,
        text,
        level=level,
        duration=duration,
        show_progress=show_progress,
        reposition=True,
    )
