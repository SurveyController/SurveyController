import asyncio
import json
import logging

import httpx
from surveycore.core.ai.runtime import AIRuntimeError

from software.core.task import ExecutionState
from software.integrations.ai.client import agenerate_answer

_AI_FILL_MAX_ATTEMPTS = 4
_AI_FILL_RETRY_BACKOFF_SECONDS = 0.4


def is_ai_timeout_runtime_error(error: object) -> bool:
    current = error if isinstance(error, BaseException) else None
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        text = str(current or "").strip().lower()
        if "timed out" in text or "timeout" in text or "超时" in text:
            return True
        next_error = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
        current = next_error if isinstance(next_error, BaseException) else None
    return False


type AIAnswer = str | list[str]


def _is_retryable_ai_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


async def generate_ai_answer_with_retry(
    prompt: str,
    *,
    question_type: str = "fill_blank",
    blank_count: int | None = None,
    ctx: ExecutionState | None = None,
    question_number: int = 0,
) -> AIAnswer:
    del question_number
    if not str(prompt or "").strip():
        raise AIRuntimeError("题干为空，无法调用 AI")
    attempt = 0
    while True:
        attempt += 1
        try:
            answer = await agenerate_answer(
                prompt, question_type=question_type, blank_count=blank_count, ctx=ctx
            )
            if (
                question_type == "multi_fill_blank"
                and isinstance(answer, str)
                and answer.lstrip().startswith("[")
            ):
                values = json.loads(answer)
                if not isinstance(values, list) or not all(
                    isinstance(value, str) for value in values
                ):
                    raise AIRuntimeError("多空答案必须是字符串数组")
                return [str(value) for value in values]
            return answer
        except Exception as exc:
            if attempt >= _AI_FILL_MAX_ATTEMPTS or not _is_retryable_ai_error(exc):
                raise AIRuntimeError(f"AI 调用失败：{exc}") from exc
            logging.warning(
                "AI 生成失败，准备重试 | attempt=%s/%s | question_type=%s | error=%s",
                attempt,
                _AI_FILL_MAX_ATTEMPTS,
                question_type,
                exc,
            )
            await asyncio.sleep(_AI_FILL_RETRY_BACKOFF_SECONDS)
