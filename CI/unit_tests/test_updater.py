from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass
from unittest.mock import MagicMock, patch

import pytest

from software.update import updater


def test_check_updates_success_and_failure() -> None:
    resp = MagicMock()
    resp.json.return_value = {
        "tag_name": "v3.2.0",
        "body": "发行说明",
        "html_url": "https://example.com/release",
    }
    with (
        patch.object(updater, "APP_VERSION", "3.1.2"),
        patch.object(updater.sys, "platform", "win32"),
        patch.object(updater.http_client, "get", return_value=resp) as get,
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

    with (
        patch.object(updater.sys, "platform", "win32"),
        patch.object(updater.http_client, "get", side_effect=RuntimeError("network down")),
    ):
        failed = updater.UpdateManager.check_updates()
    assert failed["status"] == "unknown" and failed["has_update"] is False


def test_build_remote_version_result_covers_unknown_latest_preview_and_outdated() -> None:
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
    assert outdated["status"] == "outdated" and outdated["manual_release_url"].endswith("/v3.1.4")


@pytest.mark.parametrize("accepted", [True, False])
def test_show_update_notification_confirmation_flow(accepted: bool) -> None:
    confirmation: Future[bool] = Future()
    info: dict[str, str | bool] = {"version": "3.2.0", "current_version": "3.1.2"}
    if accepted:
        info.update(
            {
                "release_notes": "修了几个坑",
                "manual_only": True,
                "manual_release_url": "https://example.com/release",
            }
        )

    @dataclass
    class UpdateWindow:
        update_info: dict[str, str | bool]
        request_confirm_dialog: MagicMock

    gui = UpdateWindow(info, MagicMock(return_value=confirmation))
    with patch.object(updater, "log_action"), patch.object(updater.webbrowser, "open") as open_mock:
        updater.show_update_notification(gui)
        open_mock.assert_not_called()
        confirmation.set_result(accepted)
    if accepted:
        open_mock.assert_called_once_with("https://example.com/release")
    else:
        open_mock.assert_not_called()
        assert "自动更新" not in gui.request_confirm_dialog.call_args.args[1]
