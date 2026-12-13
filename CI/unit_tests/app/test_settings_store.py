from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtCore import QSettings

import software.app.settings_store as settings_store


def test_app_settings_scope_and_isolated_ini(monkeypatch, tmp_path) -> None:
    qsettings = MagicMock(return_value="settings")
    monkeypatch.setenv("SURVEYCONTROLLER_QSETTINGS_FILE", "")
    monkeypatch.setattr("PySide6.QtCore.QSettings", qsettings)
    assert settings_store.app_settings() == "settings"
    qsettings.assert_called_once_with("SurveyController", "Settings")

    monkeypatch.undo()
    settings_file = tmp_path / "isolated.ini"
    monkeypatch.setenv("SURVEYCONTROLLER_QSETTINGS_FILE", str(settings_file))
    result = settings_store.app_settings()
    assert (
        Path(result.fileName()) == settings_file and result.format() == QSettings.Format.IniFormat
    )


def test_qsettings_typed_parsers() -> None:
    assert all(
        settings_store.get_bool_from_qsettings(v) is True
        for v in (True, "true", "TRUE", "1", "yes", "on", 1)
    )
    assert all(
        settings_store.get_bool_from_qsettings(v) is False
        for v in (False, "false", "0", "no", "off", "", 0)
    )
    assert settings_store.get_bool_from_qsettings(None, default=True) is True
    assert settings_store.get_bool_from_qsettings(None, default=False) is False

    assert (
        settings_store.get_int_from_qsettings("7"),
        settings_store.get_int_from_qsettings(3.8),
        settings_store.get_int_from_qsettings("-5", minimum=1),
        settings_store.get_int_from_qsettings("99", maximum=10),
        settings_store.get_int_from_qsettings(None, default=4),
        settings_store.get_int_from_qsettings("", default=5),
        settings_store.get_int_from_qsettings("bad", default=6),
        settings_store.get_int_from_qsettings(object(), default=7),
    ) == (7, 3, 1, 10, 4, 5, 6, 7)

    assert [
        settings_store.get_str_from_qsettings(v, default="fallback")
        for v in (None, "", "   ", " D:/configs ")
    ] == ["fallback", "fallback", "fallback", "D:/configs"]
