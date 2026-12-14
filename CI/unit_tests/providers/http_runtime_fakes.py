from __future__ import annotations

from typing import TypeGuard

import pytest
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests._types import JsonValue
from software.core.task import ExecutionConfig, ExecutionState
from wjx.provider import http_runtime as wjx_http


class _FakeResponse:
    def __init__(
        self,
        *,
        text: str = "success",
        payload: JsonValue | Exception = None,
        url: str = "https://wj.qq.com/api/demo",
        headers: dict[str, str] | None = None,
        history: list[JsonValue] | None = None,
        should_raise: Exception | None = None,
    ) -> None:
        self.text = text
        self._payload = {"code": "OK"} if payload is None else payload
        self.url = url
        self.headers = headers or {}
        self.history = history or []
        self._should_raise = should_raise

    def raise_for_status(self) -> None:
        if self._should_raise is not None:
            raise self._should_raise

    def json(self) -> JsonValue:
        if isinstance(self._payload, Exception):
            raise self._payload
        if is_json_value(self._payload):
            return self._payload
        raise TypeError("invalid JSON payload")


def _async_result[T](value: T):
    async def _runner(*_args: object, **_kwargs: object) -> T:
        return value

    return _runner


def setup_wjx_runtime_harness(
    monkeypatch: pytest.MonkeyPatch,
    *,
    page_html: str = "<html><body></body></html>",
    response_text: str = "success",
    questions_metadata: dict[int, SurveyQuestionMeta] | None = None,
    random_proxy_ip_enabled: bool = False,
) -> tuple[ExecutionConfig, ExecutionState, dict[str, JsonValue], dict[str, JsonValue]]:
    config = ExecutionConfig(
        url="https://www.wjx.cn/vm/demo.aspx",
        survey_provider="wjx",
        random_proxy_ip_enabled=random_proxy_ip_enabled,
    )
    config.questions_metadata = (
        questions_metadata
        if questions_metadata is not None
        else {
            1: SurveyQuestionMeta(
                num=1, title="Q1", type_code="3", options=2, option_texts=["A", "B"]
            )
        }
    )
    state = ExecutionState(config=config)
    captured: dict[str, JsonValue] = {}
    load_kwargs: dict[str, JsonValue] = {}

    async def fake_load(*_args: object, **kwargs: JsonValue) -> str:
        load_kwargs.update(kwargs)
        return page_html

    async def fake_build_action(*_args: object, **_kwargs: object) -> AnswerAction:
        return AnswerAction(
            question_num=1, kind="choice", selected_indices=(0,), record_type="single"
        )

    async def fake_post(*_args: object, **kwargs: JsonValue) -> _FakeResponse:
        captured.update(kwargs)
        return _FakeResponse(text=response_text)

    monkeypatch.setattr(wjx_http, "_load_wjx_page", fake_load)
    monkeypatch.setattr(wjx_http, "build_answer_action", fake_build_action)
    monkeypatch.setattr(wjx_http.http_client, "apost", fake_post)
    return config, state, captured, load_kwargs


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
