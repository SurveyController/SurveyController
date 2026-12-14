from __future__ import annotations

import logging
import re
import sys
import webbrowser
from concurrent.futures import Future
from typing import Protocol, TypedDict

from packaging.version import InvalidVersion, Version

import software.network.http as http_client
from software.app.app_info import APP_VERSION
from software.app.project_links import (
    GITHUB_LATEST_RELEASE_URL,
    GITHUB_RELEASE_TAG_URL,
    GITHUB_RELEASES_PAGE_URL,
    GITHUB_RELEASES_URL,
)
from software.logging.action_logger import log_action

_NOTES_PATTERNS: tuple[tuple[str, str, int], ...] = (
    (r"^#{1,6}\s*", "", re.MULTILINE),
    (r"^---+\s*$", "", re.MULTILINE),
    (r"~~(.+?)~~", r"\1", 0),
    (r"\*\*(.+?)\*\*", r"\1", 0),
    (r"(?<!\n)\*(.+?)\*", r"\1", 0),
    (r"^\s*[\*\-]\s+", "- ", re.MULTILINE),
    (r"\n{3,}", "\n\n", 0),
)


def _preview_release_notes(text: str, limit: int) -> str:
    if not text:
        return "暂无更新说明"
    cleaned = str(text)
    for pattern, repl, flags in _NOTES_PATTERNS:
        cleaned = re.sub(pattern, repl, cleaned, flags=flags)
    cleaned = cleaned.strip()
    return cleaned[:limit] + ("\n..." if len(cleaned) > limit else "")


def _parse_version_text(value: str) -> Version | None:
    try:
        return Version(str(value or "").strip())
    except InvalidVersion:
        return None


def _fetch_github_json(url: str, error_label: str) -> object:
    try:
        response = http_client.get(
            url, headers={"Accept": "application/vnd.github.v3+json"}, timeout=(10, 30)
        )
        response.raise_for_status()
        return response.json()
    except Exception as exc:
        logging.warning("%s: %s", error_label, exc)
        return None


class UpdateResult(TypedDict, total=False):
    has_update: bool
    current_version: str
    latest_version: str
    release_notes: str
    status: str
    version: str
    manual_only: bool
    manual_release_url: str


def _build_remote_version_result(
    current_version: str,
    latest_version: str,
    *,
    release_notes: str = "",
    release_url: str = "",
) -> UpdateResult:
    latest_parsed, current_parsed = (
        _parse_version_text(latest_version),
        _parse_version_text(current_version),
    )
    base: UpdateResult = {
        "has_update": False,
        "current_version": current_version,
        "latest_version": latest_version,
        "release_notes": release_notes,
    }
    if latest_parsed is None or current_parsed is None:
        return {**base, "status": "unknown"}
    if latest_parsed > current_parsed:
        return {
            **base,
            "has_update": True,
            "status": "outdated",
            "version": latest_version,
            "manual_only": True,
            "manual_release_url": release_url or f"{GITHUB_RELEASE_TAG_URL}/v{latest_version}",
        }
    return {**base, "status": "preview" if current_parsed > latest_parsed else "latest"}


def _build_github_update_result(current_version: str) -> UpdateResult:
    github_release = _fetch_github_json(GITHUB_LATEST_RELEASE_URL, "获取最新发行版失败")
    if not isinstance(github_release, dict):
        return {"has_update": False, "status": "unknown", "current_version": current_version}
    return _build_remote_version_result(
        current_version,
        str(github_release.get("tag_name", "")).lstrip("v").strip(),
        release_notes=str(github_release.get("body", "") or "").strip(),
        release_url=str(github_release.get("html_url", "") or "").strip(),
    )


class Release(TypedDict):
    version: str
    name: str
    body: str
    published_at: str
    prerelease: bool
    html_url: str


class UpdateManager:
    @staticmethod
    def check_updates() -> UpdateResult:
        if sys.platform != "win32":
            return {"has_update": False, "status": "unsupported", "current_version": APP_VERSION}
        return _build_github_update_result(APP_VERSION)

    @staticmethod
    def get_all_releases() -> list[Release]:
        releases = _fetch_github_json(GITHUB_RELEASES_URL, "获取发行版列表失败")
        if not isinstance(releases, list):
            return []
        return [
            {
                "version": str(r.get("tag_name", "")).lstrip("v"),
                "name": r.get("name", ""),
                "body": r.get("body", ""),
                "published_at": r.get("published_at", ""),
                "prerelease": bool(r.get("prerelease", False)),
                "html_url": r.get("html_url", ""),
            }
            for r in releases
            if isinstance(r, dict)
        ]


class UpdateHost(Protocol):
    @property
    def update_info(self) -> dict[str, str | bool] | None: ...
    def request_confirm_dialog(self, title: str, message: str, /) -> Future[bool]: ...


def show_update_notification(gui: UpdateHost) -> None:
    if not (info := gui.update_info):
        return
    version_payload = {"version": info.get("version", "unknown")}

    def _log(result: str) -> None:
        log_action(
            "UPDATE",
            "show_update_notification",
            "update_dialog",
            "update",
            result=result,
            payload=version_payload,
        )

    _log("shown")
    release_url = str(info.get("manual_release_url", "") or "").strip() or GITHUB_RELEASES_PAGE_URL
    message = (
        f"检测到新版本 v{info.get('version', '未知')}\n"
        f"当前版本 v{info.get('current_version', '未知')}\n\n"
        f"发布说明:\n{_preview_release_notes(str(info.get('release_notes', '')), 300)}\n\n"
        f"请前往发布页下载安装：\n{release_url}\n\n是否现在打开发布页？"
    )

    def _on_result(done: Future[bool]) -> None:
        accepted = bool(done.result())
        _log("accepted" if accepted else "declined")
        if accepted:
            webbrowser.open(release_url)

    gui.request_confirm_dialog("检查到更新", message).add_done_callback(_on_result)


__all__ = ["UpdateManager", "_preview_release_notes", "show_update_notification"]
