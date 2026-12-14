from __future__ import annotations

from PySide6.QtWidgets import QWidget

import software.ui.pages.settings.settings as settings_module
from CI.unit_tests.app._helpers import FakeSettings
from software.app.config import (
    AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY,
    AUTO_SAVE_LOGS_SETTING_KEY,
    CONFIG_DIRECTORY_SETTING_KEY,
    SHORTCUTS_SETTING_KEY,
    TASK_RESULT_SYSTEM_NOTIFICATION_SETTING_KEY,
)
from software.ui.pages.settings.settings import SettingsPage


def _make_settings_page(qtbot, monkeypatch) -> tuple[SettingsPage, FakeSettings]:
    fake_settings, window = FakeSettings(), QWidget()
    qtbot.addWidget(window)
    monkeypatch.setattr(settings_module, "app_settings", lambda: fake_settings)
    monkeypatch.setattr(
        settings_module, "get_default_user_config_directory", lambda: "D:/default-configs"
    )
    monkeypatch.setattr(
        settings_module.PythonAiSettingsAdapter, "reset_settings", lambda _self: None
    )
    page = SettingsPage(parent=window)
    page._test_parent = window
    page.show()
    return page, fake_settings


def test_settings_page_toggles_and_reset(qtbot, monkeypatch) -> None:
    page, fake_settings = _make_settings_page(qtbot, monkeypatch)
    qtbot.waitUntil(lambda: page.ask_save_card.isChecked() is True)
    card = page.shortcuts_card
    assert not card.isChecked() and not card.isExpand
    card.card.expandButton.click()
    assert not card.isExpand
    card.setChecked(True)
    assert card.isExpand and fake_settings.data[SHORTCUTS_SETTING_KEY] is True
    card.setChecked(False)
    assert not card.isExpand and fake_settings.data[SHORTCUTS_SETTING_KEY] is False
    card.setChecked(True)

    page.auto_save_logs_combo.setCurrentIndex(page.auto_save_logs_combo.findData(3))
    page._on_auto_save_logs_toggled(True)
    page._on_auto_save_log_retention_changed()
    assert fake_settings.data[AUTO_SAVE_LOGS_SETTING_KEY] is True
    assert fake_settings.data[AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY] == 3

    qtbot.waitUntil(lambda: page.auto_update_card.isChecked() is True)
    page._on_reset_ui_settings = lambda: None
    page._reset_all_settings()
    assert fake_settings.cleared is True and fake_settings.synced is True
    assert not card.isChecked() and not card.isExpand
    assert page.auto_save_logs_card.isChecked() is page._defaults[AUTO_SAVE_LOGS_SETTING_KEY]
    assert (
        page.task_result_notification_card.isChecked()
        is page._defaults[TASK_RESULT_SYSTEM_NOTIFICATION_SETTING_KEY]
    )
    assert page.config_directory_card.contentLabel.text().replace("\\", "/") == "D:/default-configs"


def test_settings_page_config_directory_change_and_failure(qtbot, monkeypatch, tmp_path) -> None:
    selected_dir = tmp_path / "custom-configs"
    monkeypatch.setattr(
        settings_module.QFileDialog, "getExistingDirectory", lambda *_a, **_kw: str(selected_dir)
    )
    page, fake_settings = _make_settings_page(qtbot, monkeypatch)
    page._on_config_directory_clicked()
    resolved = str(selected_dir.resolve())
    assert fake_settings.data[CONFIG_DIRECTORY_SETTING_KEY] == resolved
    assert page.config_directory_card.contentLabel.text() == resolved and selected_dir.is_dir()

    broken_dir = tmp_path / "broken-configs"
    bars: list[tuple[str, str, int]] = []
    monkeypatch.setattr(
        settings_module.QFileDialog, "getExistingDirectory", lambda *_a, **_kw: str(broken_dir)
    )
    monkeypatch.setattr(
        settings_module.os,
        "makedirs",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("拒绝访问")),
    )
    page2, fake_settings2 = _make_settings_page(qtbot, monkeypatch)
    page2._show_bar = lambda text, level, timeout: bars.append(
        (str(text), str(level), int(timeout))
    )
    page2._on_config_directory_clicked()
    assert CONFIG_DIRECTORY_SETTING_KEY not in fake_settings2.data
    assert bars == [("无法创建配置文件目录：拒绝访问", "error", 3500)]
