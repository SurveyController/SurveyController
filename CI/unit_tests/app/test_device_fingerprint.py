from __future__ import annotations

from types import SimpleNamespace

import software.system.device_fingerprint as device_fingerprint
from CI.unit_tests.app._helpers import FakeSettings


def test_build_stable_device_id_reads_generates_and_migrates(monkeypatch) -> None:
    existing = FakeSettings({"random_ip_auth/device_id": "sc-v2-settings"})
    monkeypatch.setattr(device_fingerprint, "app_settings", lambda: existing)
    assert device_fingerprint.build_stable_device_id() == "sc-v2-settings"

    fresh = FakeSettings()
    monkeypatch.setattr(device_fingerprint, "app_settings", lambda: fresh)
    monkeypatch.setattr(
        device_fingerprint, "read_secret", lambda _k: SimpleNamespace(value="", status="not_found")
    )
    monkeypatch.setattr(
        device_fingerprint.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex="1234567890abcdef1234567890abcdef"),
    )
    first = device_fingerprint.build_stable_device_id()
    assert first == "sc-v2-1234567890abcdef1234567890abcdef"
    assert device_fingerprint.build_stable_device_id() == first
    assert fresh.data["random_ip_auth/device_id"] == first

    migrated = FakeSettings()
    monkeypatch.setattr(device_fingerprint, "app_settings", lambda: migrated)
    monkeypatch.setattr(
        device_fingerprint,
        "read_secret",
        lambda _k: SimpleNamespace(value="sc-v2-legacy", status="ok"),
    )
    assert device_fingerprint.build_stable_device_id() == "sc-v2-legacy"
    assert migrated.data["random_ip_auth/device_id"] == "sc-v2-legacy"
