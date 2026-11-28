from __future__ import annotations

from software.application.runtime_settings_state import RuntimeSettingsState
from software.core.config.schema import RuntimeConfig
from software.providers.common import SURVEY_PROVIDER_WJX


def test_runtime_settings_state_defaults() -> None:
    state = RuntimeSettingsState()
    cfg = RuntimeConfig()

    assert state.get() == {}
    assert state.sync_from_config(cfg) == (
        {
            "target": 1,
            "threads": 1,
            "random_ip_enabled": False,
            "survey_provider": SURVEY_PROVIDER_WJX,
            "proxy_source": "default",
            "submit_interval": (0, 0),
            "answer_duration": (60, 120),
            "answer_datetime_window": ("", ""),
        },
        True,
    )


def test_runtime_settings_state_normalizes_updates() -> None:
    state = RuntimeSettingsState()

    current, changed = state.update(
        target=0,
        threads="4",
        random_ip_enabled=1,
        proxy_source="CUSTOM",
        submit_interval=(3, 1),
        answer_duration=[2, 8],
        answer_datetime_window=("2026-02-10 09:00:00", "bad"),
    )

    assert changed is True
    assert current["target"] == 1
    assert current["threads"] == 4
    assert current["random_ip_enabled"] is True
    assert current["proxy_source"] == "custom"
    assert current["submit_interval"] == (3, 3)
    assert current["answer_duration"] == (2, 8)
    assert current["answer_datetime_window"] == ("2026-02-10 09:00:00", "")


def test_runtime_settings_state_clamps_answer_duration_to_30_minutes() -> None:
    state = RuntimeSettingsState()

    current, changed = state.update(answer_duration=(1200, 9999))

    assert changed is True
    assert current["answer_duration"] == (1200, 1800)


def test_runtime_settings_state_keeps_threads_when_locked() -> None:
    state = RuntimeSettingsState()
    state.update(threads=3)

    current, changed = state.update(lock_threads=True, threads=9, target=6)

    assert changed is True
    assert current["threads"] == 3
    assert current["target"] == 6
