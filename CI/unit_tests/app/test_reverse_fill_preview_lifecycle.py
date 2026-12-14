from __future__ import annotations

from unittest.mock import MagicMock

from CI.unit_tests.app._helpers import make_workbench_presenter
from software.ui.pages.workbench.reverse_fill.preview import (
    cancel_preview,
    preview_progress,
)


def test_preview_cancel_and_progress_lifecycle(qtbot, monkeypatch) -> None:
    presenter, _, _host = make_workbench_presenter(monkeypatch, qtbot)
    page = presenter.reverse_fill_page
    ws = page.workspace_panel
    cancelling = MagicMock()
    progress = MagicMock()
    monkeypatch.setattr(ws, "set_cancelling_state", cancelling)
    monkeypatch.setattr(ws, "update_loading_progress", progress)
    cancel_event = page._preview_cancellation.begin()
    page._preview_in_flight = True
    page._preview_pending = (
        2,
        {
            "source_path": "sample.xlsx",
            "survey_provider": "wjx",
            "questions_info": [],
            "question_entries": [],
            "selected_format": "auto",
            "start_row": 1,
            "target_num": 1,
        },
    )
    page._preview_stage = "reading"
    page._preview_generation = 4
    cancel_preview(page)
    assert (
        cancel_event.is_set() and page._preview_cancel_requested and page._preview_pending is None
    )
    cancelling.assert_called_once_with("reading")

    page._preview_cancel_requested = False
    page._preview_stage = ""
    preview_progress(page, 3, "samples", 1, 2)
    progress.assert_not_called()
    preview_progress(page, 4, "samples", 1, 2)
    assert page._preview_stage == "samples"
    progress.assert_called_once_with("samples", 1, 2)
