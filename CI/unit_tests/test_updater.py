from __future__ import annotations

from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from software.update import updater


class UpdateHelperTests:
    def test_check_updates_queries_github_release(self) -> None:
        response = MagicMock()
        response.json.return_value = {
            "tag_name": "v3.2.0",
            "body": "发行说明",
            "html_url": "https://example.com/release",
        }
        with (
            patch.object(updater, "APP_VERSION", "3.1.2"),
            patch.object(updater.sys, "platform", "win32"),
            patch.object(updater.http_client, "get", return_value=response) as get,
        ):
            result = updater.UpdateManager.check_updates()
        get.assert_called_once_with(
            updater.GITHUB_LATEST_RELEASE_URL,
            headers={"Accept": "application/vnd.github.v3+json"},
            timeout=(10, 30),
        )
        assert result == {
            "has_update": True,
            "status": "outdated",
            "version": "3.2.0",
            "latest_version": "3.2.0",
            "current_version": "3.1.2",
            "release_notes": "发行说明",
            "manual_only": True,
            "manual_release_url": "https://example.com/release",
        }

    def test_check_updates_returns_unknown_when_github_request_fails(self) -> None:
        with (
            patch.object(updater.sys, "platform", "win32"),
            patch.object(updater.http_client, "get", side_effect=RuntimeError("network down")),
        ):
            result = updater.UpdateManager.check_updates()
        assert result["status"] == "unknown"
        assert result["has_update"] is False

    def test_build_remote_version_result_covers_unknown_latest_preview_and_outdated(self) -> None:
        assert updater._build_remote_version_result("3.1.2", "???", release_notes="说明") == {
            "has_update": False,
            "status": "unknown",
            "current_version": "3.1.2",
            "latest_version": "???",
            "release_notes": "说明",
        }
        assert updater._build_remote_version_result("3.1.2", "3.1.2", release_notes="说明") == {
            "has_update": False,
            "status": "latest",
            "current_version": "3.1.2",
            "latest_version": "3.1.2",
            "release_notes": "说明",
        }
        assert updater._build_remote_version_result("3.1.3", "3.1.2")["status"] == "preview"
        outdated = updater._build_remote_version_result("3.1.2", "3.1.4")
        assert outdated["status"] == "outdated"
        assert outdated["manual_release_url"].endswith("/v3.1.4")

    def test_show_update_notification_opens_browser_for_manual_only_update(self) -> None:
        confirmation: Future[bool] = Future()
        gui = SimpleNamespace(
            update_info={
                "version": "3.2.0",
                "current_version": "3.1.2",
                "release_notes": "修了几个坑",
                "manual_only": True,
                "manual_release_url": "https://example.com/release",
            },
            request_confirm_dialog=MagicMock(return_value=confirmation),
        )
        with (
            patch.object(updater, "log_action"),
            patch.object(updater.webbrowser, "open") as open_mock,
        ):
            updater.show_update_notification(gui)
            open_mock.assert_not_called()
            confirmation.set_result(True)
        open_mock.assert_called_once_with("https://example.com/release")

    def test_show_update_notification_does_not_open_release_when_declined(self) -> None:
        confirmation: Future[bool] = Future()
        gui = SimpleNamespace(
            update_info={"version": "3.2.0", "current_version": "3.1.2"},
            request_confirm_dialog=MagicMock(return_value=confirmation),
        )
        with patch.object(updater.webbrowser, "open") as open_mock:
            updater.show_update_notification(gui)
            confirmation.set_result(False)
        open_mock.assert_not_called()
        assert "自动更新" not in gui.request_confirm_dialog.call_args.args[1]
