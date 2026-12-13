from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from software.ui.pages.workbench.reverse_fill.preview import (
    PreviewCancellation,
    cancel_preview,
    preview_progress,
)


def test_preview_cancel_and_progress_lifecycle() -> None:
    control = PreviewCancellation()
    cancel_event = control.begin()
    ws = SimpleNamespace(set_cancelling_state=MagicMock(), update_loading_progress=MagicMock())
    page = SimpleNamespace(
        _preview_in_flight=True,
        _preview_cancel_requested=False,
        _preview_pending=(2, {}),
        _preview_cancellation=control,
        _preview_stage="reading",
        _preview_generation=4,
        workspace_panel=ws,
    )
    cancel_preview(page)
    assert (
        cancel_event.is_set() and page._preview_cancel_requested and page._preview_pending is None
    )
    ws.set_cancelling_state.assert_called_once_with("reading")

    page._preview_cancel_requested = False
    page._preview_stage = ""
    preview_progress(page, 3, "samples", 1, 2)
    ws.update_loading_progress.assert_not_called()
    preview_progress(page, 4, "samples", 1, 2)
    assert page._preview_stage == "samples"
    ws.update_loading_progress.assert_called_once_with("samples", 1, 2)
