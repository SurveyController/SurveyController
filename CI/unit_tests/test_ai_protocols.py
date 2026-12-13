from __future__ import annotations

import pytest

import software.integrations.ai.client as client_module
import software.integrations.ai.protocols as protocols
from CI.unit_tests._test_helpers import FakeJsonResponse
from software.integrations.ai.client import AI_MODE_PROVIDER, QUESTION_TYPE_FILL, save_ai_settings
from software.integrations.ai.protocols import (
    _extract_chat_completion_text,
    _extract_responses_text,
    _resolve_custom_endpoint,
)


@pytest.fixture(autouse=True)
def _init_ai_settings() -> None:
    save_ai_settings(
        ai_mode=AI_MODE_PROVIDER,
        provider="custom",
        api_key="test-key",
        base_url="https://example.com/v1",
        api_protocol="responses",
        model="demo-model",
        system_prompt="测试提示词",
    )


def test_resolve_custom_endpoint_variants_and_errors() -> None:
    assert _resolve_custom_endpoint("https://example.com/v1", "responses") == (
        "responses",
        "https://example.com/v1/responses",
        False,
    )
    assert _resolve_custom_endpoint(" https://example.com/v1/chat/completions/ ", "auto") == (
        "chat_completions",
        "https://example.com/v1/chat/completions",
        True,
    )
    assert _resolve_custom_endpoint("https://example.com/v1/responses", "chat") == (
        "responses",
        "https://example.com/v1/responses",
        True,
    )
    with pytest.raises(RuntimeError, match="旧版 /completions"):
        _resolve_custom_endpoint("https://example.com/v1/completions", "auto")
    with pytest.raises(RuntimeError, match="Base URL"):
        _resolve_custom_endpoint("   ", "auto")


def test_extract_text_helpers_cover_chat_responses_and_errors() -> None:
    assert (
        _extract_chat_completion_text(
            {
                "choices": [
                    {
                        "message": {
                            "content": [
                                {"type": "text", "text": "第一句"},
                                {"type": "output_text", "text": "第二句"},
                            ]
                        }
                    }
                ]
            }
        )
        == "第一句\n第二句"
    )
    assert (
        _extract_chat_completion_text({"choices": [{"message": {"content": "  直接文本  "}}]})
        == "直接文本"
    )
    assert (
        _extract_responses_text(
            {"output": [{"content": [{"type": "output_text", "text": "连接成功"}]}]}
        )
        == "连接成功"
    )
    assert _extract_responses_text({"output_text": "  顶层文本  "}) == "顶层文本"
    with pytest.raises(RuntimeError, match="choices"):
        _extract_chat_completion_text({})
    with pytest.raises(RuntimeError, match="内容为空"):
        _extract_chat_completion_text({"choices": [{"message": {"content": []}}]})
    with pytest.raises(RuntimeError, match="内容为空"):
        _extract_responses_text({"output": [{"content": [{"type": "image", "text": "忽略"}]}]})


@pytest.mark.asyncio
async def test_ai_calls_build_expected_payloads_and_wrap_failures(monkeypatch) -> None:
    captured = []

    async def _apost(url, **kw):
        captured.append((url, kw))
        return FakeJsonResponse(
            {"choices": [{"message": {"content": "chat ok"}}]}
            if url.endswith("/chat")
            else {"output_text": "responses ok"}
        )

    monkeypatch.setattr(protocols.http_client, "apost", _apost)
    assert (
        await protocols.acall_chat_completions("https://api/chat", "k", "m", "问题", "系统")
        == "chat ok"
    )
    assert (
        await protocols.acall_responses_api("https://api/responses", "k", "m", "问题", "系统")
        == "responses ok"
    )
    assert captured[0][1]["headers"]["Authorization"] == "Bearer k"
    assert captured[0][1]["json"]["messages"][1]["content"] == "请简短回答这个问卷问题：问题"
    assert captured[1][1]["json"]["input"] == "请简短回答这个问卷问题：问题"

    async def _fail(*_a, **_kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(protocols.http_client, "apost", _fail)
    with pytest.raises(RuntimeError, match="API 调用失败"):
        await protocols.acall_chat_completions("https://api/chat", "k", "m", "问题", "系统")


@pytest.mark.asyncio
async def test_generate_answer_tries_chat_then_falls_back_to_responses_in_auto_mode(
    monkeypatch,
) -> None:
    save_ai_settings(api_protocol="auto")
    calls: list[str] = []

    async def _fake_chat(*_a, **_kw):
        calls.append("chat")
        raise RuntimeError("404 not found")

    async def _fake_responses(*_a, **_kw):
        calls.append("responses")
        return "回退成功"

    monkeypatch.setattr(client_module, "acall_chat_completions", _fake_chat)
    monkeypatch.setattr(client_module, "acall_responses_api", _fake_responses)
    assert (
        await client_module.agenerate_answer(
            "测试问题", question_type=QUESTION_TYPE_FILL, blank_count=1
        )
        == "回退成功"
    )
    assert calls == ["chat", "responses"]
