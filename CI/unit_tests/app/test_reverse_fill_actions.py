from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from software.ui.pages.workbench.reverse_fill import actions


class _Edit:
    def __init__(self, text: str = "") -> None:
        self._text = text

    def text(self) -> str:
        return self._text

    def setText(self, value: str) -> None:
        self._text = value


class _Signal:
    def __init__(self) -> None:
        self.values: list[object] = []

    def emit(self, value: object) -> None:
        self.values.append(value)


def _make_page() -> SimpleNamespace:
    return SimpleNamespace(
        _last_spec=None,
        _last_error="",
        _parsed_url="https://www.wjx.cn/vm/test.aspx",
        _survey_provider="",
        _survey_title="",
        _source_path="",
        _parse_requested_from_reverse_fill=False,
        _reverse_fill_threads_value=1,
        _selected_format_value="auto",
        _start_row_value=1,
        _issue_question_nums=[],
        _open_wizard_handler=None,
        _toast=MagicMock(),
        _refresh_preview=MagicMock(),
        _context_ready=MagicMock(return_value=True),
        open_workspace_step=MagicMock(),
        reset_run_progress=MagicMock(),
        surveyUrlChanged=_Signal(),
        configurationChanged=_Signal(),
        url_edit=_Edit("https://www.wjx.cn/vm/test.aspx"),
        controller=SimpleNamespace(parse_survey=MagicMock(), survey_provider="wjx"),
    )


class ReverseFillActionsTests:
    def test_prepare_start_does_not_restart_preview_while_validation_is_running(self) -> None:
        page = _make_page()
        page._preview_in_flight = True

        assert actions.prepare_reverse_fill_start_target(page) is False

        page._refresh_preview.assert_not_called()
        page._toast.assert_called_once()

    def test_prepare_start_target_blocks_when_blocking_issues_exist(self) -> None:
        page = _make_page()
        page._last_spec = SimpleNamespace(target_num=5, blocking_issue_count=1)

        assert actions.prepare_reverse_fill_start_target(page) is False
        page._toast.assert_called_once()

    def test_prepare_start_target_and_start_clicked_cover_reset_flow(self) -> None:
        coordinator = SimpleNamespace(
            set_reverse_fill_target=MagicMock(),
            is_completed_run=MagicMock(return_value=True),
            start_reverse_fill=MagicMock(return_value=True),
        )
        page = _make_page()
        page._last_spec = SimpleNamespace(target_num=3, blocking_issue_count=0)
        page._run_coordinator = coordinator

        with (
            patch.object(actions, "set_last_progress") as set_progress,
            patch.object(actions, "set_completion_notified") as set_notified,
        ):
            assert actions.prepare_reverse_fill_start_target(page) is True
            actions.on_start_clicked(page)

        coordinator.set_reverse_fill_target.assert_called_with(3)
        page.reset_run_progress.assert_called_once_with(3)
        set_progress.assert_called_once_with(page, 0)
        set_notified.assert_called_once_with(page, False)

        bad_page = _make_page()
        bad_page._last_spec = SimpleNamespace(target_num=0, blocking_issue_count=0)
        assert actions.prepare_reverse_fill_start_target(bad_page) is False
        bad_page._toast.assert_called()

    def test_validate_parse_and_file_path_actions_cover_main_branches(self, tmp_path) -> None:
        page = _make_page()
        xlsx_path = tmp_path / "data.xlsx"
        xlsx_path.write_text("ok", encoding="utf-8")

        with (
            patch.object(actions, "is_supported_survey_url", return_value=True),
            patch.object(actions, "is_wjx_survey_url", return_value=True),
        ):
            assert actions.validate_reverse_fill_start_url(page) is True

        page.url_edit.setText("https://bad")
        with patch.object(actions, "is_supported_survey_url", return_value=False):
            assert actions.validate_reverse_fill_start_url(page) is False

        actions.apply_excel_source_path(page, str(xlsx_path))
        assert page._source_path == str(xlsx_path)
        page._refresh_preview.assert_called_once()
        page.open_workspace_step.assert_called_once()

        page._refresh_preview.reset_mock()
        actions.apply_excel_source_path(page, str(tmp_path / "bad.txt"))
        page._toast.assert_called()

        page.url_edit.setText("https://wj.qq.com/s2/123/abc/")
        with (
            patch.object(actions, "is_supported_survey_url", return_value=True),
            patch.object(actions, "is_wjx_survey_url", return_value=False),
        ):
            actions.on_parse_clicked(page)
        page.controller.parse_survey.assert_not_called()

        page.url_edit.setText("https://wjx.cn/test")
        with (
            patch.object(actions, "is_supported_survey_url", return_value=True),
            patch.object(actions, "detect_survey_provider", return_value="wjx"),
            patch.object(actions, "is_wjx_survey_url", return_value=True),
            patch.object(actions, "log_action") as log_action,
        ):
            actions.on_parse_clicked(page)
        assert page._parse_requested_from_reverse_fill is True
        assert page.surveyUrlChanged.values == ["https://wjx.cn/test"]
        page.controller.parse_survey.assert_called_once_with("https://wjx.cn/test")
        log_action.assert_called_once()

    def test_threads_format_and_start_row_change_handlers(self) -> None:
        page = _make_page()
        page._source_path = "D:/demo.xlsx"

        actions.on_reverse_fill_threads_changed(page, 4)
        assert page._reverse_fill_threads_value == 4
        assert page.configurationChanged.values[-1] == {"reverse_fill_threads": 4}
        page._refresh_preview.assert_not_called()

        actions.on_format_changed(page, "wjx_sequence")
        assert page._selected_format_value == "wjx_sequence"
        assert page.configurationChanged.values[-1] == {"reverse_fill_format": "wjx_sequence"}
        assert page._refresh_preview.call_count == 1

        actions.on_start_row_changed(page, 3)
        assert page._start_row_value == 3
        assert page.configurationChanged.values[-1] == {"reverse_fill_start_row": 3}
        assert page._refresh_preview.call_count == 2

    def test_parse_result_failure_and_open_wizard_cover_feedback_paths(self) -> None:
        page = _make_page()
        page._parse_requested_from_reverse_fill = True
        page.url_edit.setText("https://wjx.cn/test")
        page.controller.survey_provider = "wjx"
        page._issue_question_nums = [0, "3", 5]

        with patch.object(actions, "replace_feedback_progress_infobar") as replace_progress:
            actions.on_survey_parsed(
                page,
                [{"num": 1, "title": "Q1", "unsupported": True}, {"num": 2, "title": "Q2"}],
                "标题",
            )
        replace_progress.assert_called_once_with(page)
        assert page._survey_title == "标题"
        assert page._parsed_url == "https://wjx.cn/test"
        page.open_workspace_step.assert_called_once()
        page._toast.assert_called()

        page._parse_requested_from_reverse_fill = True
        with patch.object(actions, "replace_feedback_progress_infobar") as replace_progress:
            actions.on_survey_parse_failed(page, "问卷已暂停")
        replace_progress.assert_called_once_with(page)
        assert page._parse_requested_from_reverse_fill is False

        page._open_wizard_handler = MagicMock()
        actions.open_wizard(page)
        page._open_wizard_handler.assert_called_once_with([3, 5])
