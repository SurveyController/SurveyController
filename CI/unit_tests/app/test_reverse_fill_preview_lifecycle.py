from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from software.ui.pages.workbench.reverse_fill.preview import (
    PreviewCancellation,
    cancel_preview,
    preview_progress,
)


def test_preview_cancel_requests_cooperative_stop_without_waiting() -> None:
    control = PreviewCancellation()
    cancel_event = control.begin()
    workspace_panel = SimpleNamespace(set_cancelling_state=MagicMock())
    page = SimpleNamespace(
        _preview_in_flight=True,
        _preview_cancel_requested=False,
        _preview_pending=(2, {}),
        _preview_cancellation=control,
        _preview_stage="reading",
        workspace_panel=workspace_panel,
    )

    cancel_preview(page)

    assert cancel_event.is_set()
    assert page._preview_cancel_requested
    assert page._preview_pending is None
    workspace_panel.set_cancelling_state.assert_called_once_with("reading")


def test_preview_progress_ignores_stale_result_and_updates_workspace_panel() -> None:
    workspace_panel = SimpleNamespace(update_loading_progress=MagicMock())
    page = SimpleNamespace(
        _preview_generation=4,
        _preview_cancel_requested=False,
        _preview_in_flight=True,
        _preview_stage="",
        workspace_panel=workspace_panel,
    )

    preview_progress(page, 3, "samples", 1, 2)
    workspace_panel.update_loading_progress.assert_not_called()

    preview_progress(page, 4, "samples", 1, 2)
    assert page._preview_stage == "samples"
    workspace_panel.update_loading_progress.assert_called_once_with("samples", 1, 2)
