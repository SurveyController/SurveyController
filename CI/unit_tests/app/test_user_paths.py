from __future__ import annotations

import os

from PySide6.QtCore import QCoreApplication, QStandardPaths

import software.app.user_paths as user_paths
from CI.unit_tests.app._helpers import FakeSettings


def _dir_settings(path: str) -> FakeSettings:
    return FakeSettings({user_paths.CONFIG_DIRECTORY_SETTING_KEY: path})


def test_standard_roots_fallback_and_ensure_directories(monkeypatch, tmp_path) -> None:
    cfg_root = tmp_path / "config-root" / "SurveyController" / "Settings"
    loc_root = tmp_path / "local-root" / "SurveyController" / "Settings"
    monkeypatch.setattr(user_paths, "configure_qt_application_metadata", lambda: None)
    monkeypatch.setattr(QCoreApplication, "applicationName", lambda: "Settings")
    monkeypatch.setattr(QCoreApplication, "organizationName", lambda: "SurveyController")
    locs = {
        QStandardPaths.StandardLocation.AppDataLocation: str(cfg_root),
        QStandardPaths.StandardLocation.AppLocalDataLocation: str(loc_root),
    }
    monkeypatch.setattr(QStandardPaths, "writableLocation", locs.__getitem__)

    for fn, expected in (
        (user_paths.get_roaming_app_data_root, cfg_root.parent.parent),
        (user_paths.get_local_app_data_root, loc_root.parent.parent),
        (user_paths.get_user_config_root, cfg_root.parent),
        (user_paths.get_user_local_data_root, loc_root.parent),
        (user_paths.get_user_logs_directory, loc_root.parent / "logs"),
        (user_paths.get_user_cache_directory, loc_root.parent / "cache"),
        (user_paths.get_user_updates_directory, loc_root.parent / "updates"),
        (user_paths.get_default_runtime_config_path, cfg_root.parent / "configs" / "config.json"),
        (user_paths.get_legacy_runtime_config_path, cfg_root.parent / "config.json"),
    ):
        assert fn() == str(expected)

    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda _loc: "")
    monkeypatch.setattr(user_paths.os.path, "expanduser", lambda _p: str(tmp_path))
    assert user_paths.get_roaming_app_data_root() == str(tmp_path / "AppData" / "Roaming")
    assert user_paths.get_local_app_data_root() == str(tmp_path / "AppData" / "Local")

    for name, rel in (
        ("get_user_config_root", "config-root"),
        ("get_user_config_directory", "config-root/configs"),
        ("get_user_local_data_root", "local-root"),
        ("get_user_logs_directory", "local-root/logs"),
        ("get_user_cache_directory", "local-root/cache"),
        ("get_user_updates_directory", "local-root/updates"),
    ):
        monkeypatch.setattr(user_paths, name, lambda r=rel: str(tmp_path / r))
    created = user_paths.ensure_user_data_directories()
    assert created and all(os.path.isdir(p) for p in created)


def test_config_directory_override_default_and_legacy_conflict(monkeypatch, tmp_path) -> None:
    override_dir, selected_dir, legacy_dir = (
        tmp_path / "custom-configs",
        tmp_path / "selected-configs",
        tmp_path / "SurveyController",
    )
    assert user_paths.resolve_user_config_directory(_dir_settings(str(override_dir))) == str(
        override_dir.resolve()
    )
    assert user_paths.get_default_runtime_config_path(_dir_settings(str(selected_dir))) == str(
        selected_dir.resolve() / "config.json"
    )
    monkeypatch.setattr(user_paths, "get_user_config_root", lambda: str(legacy_dir))
    assert user_paths.get_default_user_config_directory() == str(legacy_dir / "configs")
    assert user_paths.get_default_runtime_config_path(_dir_settings(str(legacy_dir))) == str(
        legacy_dir.resolve() / "runtime-config.json"
    )
