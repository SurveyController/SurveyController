from __future__ import annotations

import logging
from typing import Any

from software.core.task import ExecutionState
from software.integrations.ai.errors import AIConfigurationError
from software.integrations.ai.protocols import (
    _RESPONSES_SUFFIX,
    _is_endpoint_mismatch_error,
    _normalize_endpoint_url,
    _resolve_custom_endpoint,
    acall_chat_completions,
    acall_responses_api,
)
from software.integrations.ai.settings import (
    AI_MODE_PROVIDER,
    AI_PROVIDERS,
    CUSTOM_API_PROTOCOLS,
    DEFAULT_SYSTEM_PROMPT_PROVIDER,
    QUESTION_TYPE_FILL,
    QUESTION_TYPE_MULTI,
    _normalize_custom_api_protocol,
    get_ai_readiness_error,
    get_ai_settings,
    get_default_system_prompt,
    save_ai_settings,
    update_ai_session,
)

logger = logging.getLogger(__name__)

__all__ = [
    "AI_MODE_PROVIDER",
    "AI_PROVIDERS",
    "CUSTOM_API_PROTOCOLS",
    "DEFAULT_SYSTEM_PROMPT_PROVIDER",
    "QUESTION_TYPE_FILL",
    "QUESTION_TYPE_MULTI",
    "acall_ai_completion",
    "agenerate_answer",
    "atest_connection",
    "get_ai_readiness_error",
    "get_ai_settings",
    "get_default_system_prompt",
    "save_ai_settings",
    "update_ai_session",
]


async def acall_ai_completion(
    user_prompt: str,
    *,
    system_prompt: str,
    config: dict[str, Any] | None = None,
    max_tokens: int = 600,
    temperature: float = 0.1,
) -> str:
    resolved_config = get_ai_settings() if config is None else dict(config)
    readiness_error = get_ai_readiness_error(resolved_config)
    if readiness_error:
        raise AIConfigurationError(f"AI 配置不完整：{readiness_error}")

    api_key = str(resolved_config.get("api_key") or "")
    if not api_key:
        raise AIConfigurationError("请先配置 API Key")

    base_url = str(resolved_config.get("base_url") or "")
    api_protocol = _normalize_custom_api_protocol(resolved_config.get("api_protocol"))
    model = str(resolved_config.get("model") or "")
    if not base_url:
        raise AIConfigurationError("OpenAI 兼容模式需要配置 Base URL")
    if not model:
        raise AIConfigurationError("OpenAI 兼容模式需要配置模型名称")

    resolved_protocol, request_url, has_explicit_endpoint = _resolve_custom_endpoint(
        base_url, api_protocol
    )
    if resolved_protocol == "responses":
        return await acall_responses_api(
            request_url,
            api_key,
            model,
            user_prompt,
            system_prompt,
            raw_user_message=True,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    try:
        return await acall_chat_completions(
            request_url,
            api_key,
            model,
            user_prompt,
            system_prompt,
            raw_user_message=True,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    except Exception as exc:
        if has_explicit_endpoint or api_protocol != "auto" or not _is_endpoint_mismatch_error(exc):
            raise
        fallback_url = f"{_normalize_endpoint_url(base_url)}{_RESPONSES_SUFFIX}"
        return await acall_responses_api(
            fallback_url,
            api_key,
            model,
            user_prompt,
            system_prompt,
            raw_user_message=True,
            max_tokens=max_tokens,
            temperature=temperature,
        )


async def agenerate_answer(
    question_title: str,
    *,
    question_type: str = QUESTION_TYPE_FILL,
    blank_count: int | None = None,
    ctx: ExecutionState | None = None,
) -> str | list[str]:

    config = get_ai_settings()
    readiness_error = get_ai_readiness_error(config)
    if readiness_error:
        raise AIConfigurationError(f"AI 配置不完整：{readiness_error}")

    system_prompt = str(config.get("system_prompt") or "").strip() or get_default_system_prompt()

    api_key = str(config.get("api_key") or "")
    if not api_key:
        raise AIConfigurationError("请先配置 API Key")

    base_url = str(config.get("base_url") or "")
    api_protocol = _normalize_custom_api_protocol(config.get("api_protocol"))
    model = str(config.get("model") or "")
    if not base_url:
        raise AIConfigurationError("OpenAI 兼容模式需要配置 Base URL")
    if not model:
        raise AIConfigurationError("OpenAI 兼容模式需要配置模型名称")
    resolved_protocol, request_url, has_explicit_endpoint = _resolve_custom_endpoint(
        base_url, api_protocol
    )
    if resolved_protocol == "responses":
        return await acall_responses_api(request_url, api_key, model, question_title, system_prompt)
    try:
        return await acall_chat_completions(
            request_url, api_key, model, question_title, system_prompt
        )
    except Exception as exc:
        if has_explicit_endpoint or api_protocol != "auto" or not _is_endpoint_mismatch_error(exc):
            raise
        fallback_url = f"{_normalize_endpoint_url(base_url)}{_RESPONSES_SUFFIX}"
        return await acall_responses_api(
            fallback_url, api_key, model, question_title, system_prompt
        )


async def atest_connection() -> str:

    try:
        provider = get_ai_settings().get("provider")
        logger.info("AI 连接测试开始 | provider=%s", provider)
        result = await agenerate_answer(
            "这是一个测试问题，请回复'连接成功'",
            question_type=QUESTION_TYPE_FILL,
            blank_count=1,
        )
        preview = " | ".join(result[:3]) if isinstance(result, list) else str(result)
        logger.info("AI 连接测试成功 | provider=%s | preview=%s", provider, preview[:80])
        return f"连接成功！AI 回复: {preview[:50]}..."
    except Exception as exc:
        logger.error("AI 连接测试失败: %s", exc)
        return f"连接失败: {exc}"
