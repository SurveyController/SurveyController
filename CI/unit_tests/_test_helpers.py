from __future__ import annotations

from typing import TypeGuard

import pytest

from CI.unit_tests._types import JsonValue
from software.network.proxy.session import auth
from software.network.proxy.session.models import RandomIPSession


class FakeSettings:
    def __init__(self) -> None:
        self.values: dict[str, JsonValue] = {}
        self.removed: list[str] = []
        self.synced = 0

    def value(self, key: str, default: JsonValue = None) -> JsonValue:
        return self.values.get(key, default)

    def setValue(self, key: str, value: JsonValue) -> None:
        self.values[key] = value

    def remove(self, key: str) -> None:
        self.removed.append(key)
        self.values.pop(key, None)

    def sync(self) -> None:
        self.synced += 1


class FakeJsonResponse:
    def __init__(
        self,
        payload: JsonValue | Exception = None,
        status_code: int = 200,
        *,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text

    def json(self) -> JsonValue:
        if isinstance(self._payload, Exception):
            raise self._payload
        if is_json_value(self._payload):
            return self._payload
        raise TypeError("invalid JSON payload")

    def raise_for_status(self) -> None:
        return None


def is_json_value(value: object) -> TypeGuard[JsonValue]:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, list):
        return all(is_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and is_json_value(item) for key, item in value.items()
        )
    return False


def reset_auth_state(session: RandomIPSession | None = None, *, loaded: bool = True) -> None:
    auth._session_loaded = loaded
    auth._session = session or RandomIPSession(device_id="device-1")
    auth._session_revision = 0
    auth._authentication_future = None


def patch_auth_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[FakeSettings, dict[str, str], dict[str, str]]:
    settings = FakeSettings()
    access = {"value": ""}
    activation = {"value": ""}
    monkeypatch.setattr(auth, "_get_settings", lambda: settings)
    monkeypatch.setattr(auth.store, "load_access_token", lambda: access["value"])
    monkeypatch.setattr(auth.store, "load_activation_token", lambda: activation["value"])
    monkeypatch.setattr(
        auth.store, "persist_access_token", lambda v: access.__setitem__("value", v)
    )
    monkeypatch.setattr(
        auth.store, "persist_activation_token", lambda v: activation.__setitem__("value", v)
    )
    return settings, access, activation
