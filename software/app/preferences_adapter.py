from __future__ import annotations

from threading import local

from software.app.settings_store import app_settings
from software.application.ports import PreferencesStorePort


class QSettingsPreferences:
    def __init__(self, settings: PreferencesStorePort | None = None) -> None:
        self._provided = settings
        self._local = local()

    @property
    def _settings(self) -> PreferencesStorePort:
        if self._provided is not None:
            return self._provided
        if not hasattr(self._local, "settings"):
            self._local.settings = app_settings()
        return self._local.settings

    def value(self, key: str, default: object = None) -> object:
        return self._settings.value(key, default)

    def setValue(self, key: str, value: object) -> None:
        self._settings.setValue(key, value)

    def remove(self, key: str) -> None:
        self._settings.remove(key)

    def sync(self) -> None:
        self._settings.sync()

    def clear(self) -> None:
        self._settings.clear()


__all__ = ["QSettingsPreferences"]
