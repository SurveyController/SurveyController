from __future__ import annotations

from software.application.ports import AiSettingsPort
from software.integrations.ai import (
    AI_PROVIDERS,
    atest_connection,
    get_ai_settings,
    get_default_system_prompt,
    reset_ai_settings,
    save_ai_settings,
    update_ai_session,
)


class PythonAiSettingsAdapter(AiSettingsPort):
    @property
    def providers(self) -> dict[str, dict[str, str]]:
        return AI_PROVIDERS

    def default_system_prompt(self) -> str:
        return get_default_system_prompt()

    def get_settings(self) -> dict[str, str]:
        return get_ai_settings()

    def save_settings(self, **values: str | None) -> None:
        save_ai_settings(**values)

    def update_session(self, config: dict[str, str]) -> dict[str, str]:
        return update_ai_session(config)

    def reset_settings(self) -> None:
        reset_ai_settings()

    async def test_connection(self) -> str:
        return await atest_connection()


__all__ = ["PythonAiSettingsAdapter"]
