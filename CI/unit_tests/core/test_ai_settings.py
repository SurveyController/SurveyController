from __future__ import annotations

import pytest

from CI.unit_tests._test_helpers import FakeSettings
from software.app.settings_store import app_settings
from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.core.task import ExecutionConfig
from software.integrations.ai import client, settings
from software.integrations.ai.errors import AIConfigurationError


def test_legacy_ai_settings_ignore_persisted_key_and_preserve_other_preferences() -> None:
    store = app_settings()
    for k, v in {
        "mode": "free",
        "provider": "custom",
        "api_key": "test-key",
        "base_url": "https://example.test/v1",
        "api_protocol": "responses",
        "model": "test-model",
        "system_prompt": "用户提示词",
    }.items():
        store.setValue(f"ai/{k}", v)
    store.sync()
    config = settings.get_ai_settings()
    assert config["ai_mode"] == "provider" and config["api_key"] == ""
    assert settings.get_ai_readiness_error(config) == "缺少 API Key"
    settings.save_ai_settings(ai_mode="free")
    settings._RUNTIME_AI_SETTINGS = None
    restored = settings.get_ai_settings()
    assert restored["api_key"] == "" and restored["provider"] == config["provider"]
    assert restored["system_prompt"] == config["system_prompt"]
    assert store.value("ai/mode") == "provider" and store.value("ai/api_key") == "test-key"


def test_saving_ai_session_keeps_new_api_key_out_of_qsettings() -> None:
    store = app_settings()
    store.remove("ai/api_key")
    settings._RUNTIME_AI_SETTINGS = None
    settings.save_ai_settings(
        provider="custom",
        api_key="process-only-key",
        base_url="https://example.test/v1",
        model="test-model",
    )
    assert (
        settings.get_ai_settings()["api_key"] == "process-only-key"
        and store.value("ai/api_key") is None
    )


def test_ai_defaults_and_runtime_config_serialization() -> None:
    config = settings.get_ai_settings()
    assert (
        config["ai_mode"] == "provider"
        and settings.get_ai_readiness_error(config) == "缺少 API Key、Base URL、模型 ID"
    )
    assert '["答案1", "答案2"]' in config["system_prompt"]
    assert RuntimeConfig().ai_mode == ExecutionConfig().ai_mode == "provider"

    rc = deserialize_runtime_config(
        {
            "ai_mode": "free",
            "ai_provider": "custom",
            "ai_api_key": "test-key",
            "ai_base_url": "https://example.test/v1",
            "ai_model": "test-model",
            "ai_system_prompt": "用户提示词",
        }
    )
    payload = serialize_runtime_config(rc)
    assert (
        payload["ai_mode"] == "provider"
        and "ai_api_key" not in payload
        and payload["ai_system_prompt"] == "用户提示词"
    )
    assert serialize_runtime_config(rc, include_secrets=True)["ai_api_key"] == "test-key"


@pytest.mark.asyncio
async def test_missing_key_fails_before_provider_request(monkeypatch) -> None:
    monkeypatch.setattr(
        client, "get_ai_settings", lambda: {"ai_mode": "provider", "provider": "custom"}
    )
    monkeypatch.setattr(
        client,
        "acall_chat_completions",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("配置不完整时不得发送请求")),
    )
    with pytest.raises(AIConfigurationError, match="缺少 API Key"):
        await client.agenerate_answer("题目")


def test_ai_settings_normalize_legacy_builtin_provider_to_openai_compatible(monkeypatch) -> None:
    fake_store = FakeSettings()
    fake_store.values = {
        "ai/provider": "deepseek",
        "ai/base_url": "https://example.test/v1",
        "ai/model": "legacy-model",
    }
    monkeypatch.setattr(settings, "_get_settings_store", lambda: fake_store)
    settings._RUNTIME_AI_SETTINGS = None
    config = settings.get_ai_settings()
    assert set(settings.AI_PROVIDERS) == {"custom"}
    assert (config["provider"], config["base_url"], config["model"]) == (
        "custom",
        "https://example.test/v1",
        "legacy-model",
    )
    settings._RUNTIME_AI_SETTINGS = None


@pytest.mark.asyncio
async def test_response_protocol_uses_configured_provider_endpoint(monkeypatch) -> None:
    settings.save_ai_settings(
        provider="custom",
        api_key="test-key",
        base_url="https://example.test/v1",
        api_protocol="responses",
        model="test-model",
        system_prompt="用户提示词",
    )
    calls = []

    async def provider_request(*args):
        calls.append(args)
        return "答案"

    monkeypatch.setattr(client, "acall_responses_api", provider_request)
    assert await client.agenerate_answer("题目") == "答案"
    assert calls == [
        ("https://example.test/v1/responses", "test-key", "test-model", "题目", "用户提示词")
    ]
