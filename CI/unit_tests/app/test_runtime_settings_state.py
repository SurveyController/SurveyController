from __future__ import annotations

from software.application.runtime_settings_state import RuntimeSettingsState
from software.core.config.schema import RuntimeConfig
from software.providers.common import SURVEY_PROVIDER_WJX


def test_runtime_settings_state_defaults_and_normalization() -> None:
    state = RuntimeSettingsState()
    assert state.get() == {}
    assert state.sync_from_config(RuntimeConfig()) == (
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
    assert (
        current["target"],
        current["threads"],
        current["random_ip_enabled"],
        current["proxy_source"],
        current["submit_interval"],
        current["answer_duration"],
        current["answer_datetime_window"],
    ) == (1, 4, True, "custom", (3, 3), (2, 8), ("2026-02-10 09:00:00", ""))

    clamped, changed2 = state.update(answer_duration=(1200, 9999))
    assert changed2 is True and clamped["answer_duration"] == (1200, 1800)

    state.update(threads=3)
    locked, changed3 = state.update(lock_threads=True, threads=9, target=6)
    assert changed3 is True and (locked["threads"], locked["target"]) == (3, 6)
