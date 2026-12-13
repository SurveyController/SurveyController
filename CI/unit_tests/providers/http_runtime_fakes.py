from __future__ import annotations

from typing import Any

from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.task import ExecutionConfig, ExecutionState
from wjx.provider import http_runtime as wjx_http


class _FakeResponse:
    def __init__(
        self,
        *,
        text: str = "success",
        payload: Any = None,
        url: str = "https://wj.qq.com/api/demo",
        headers: dict[str, str] | None = None,
        history: list[Any] | None = None,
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

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _async_result(value):
    async def _runner(*_args, **_kwargs):
        return value

    return _runner


def setup_wjx_runtime_harness(
    monkeypatch: Any,
    *,
    page_html: str = "<html><body></body></html>",
    response_text: str = "success",
    questions_metadata: dict[int, SurveyQuestionMeta] | None = None,
    **config_kwargs: Any,
) -> tuple[ExecutionConfig, ExecutionState, dict[str, Any], dict[str, Any]]:
    config = ExecutionConfig(
        url="https://www.wjx.cn/vm/demo.aspx", survey_provider="wjx", **config_kwargs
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
    captured: dict[str, Any] = {}
    load_kwargs: dict[str, Any] = {}

    async def fake_load(*_args, **kwargs):
        load_kwargs.update(kwargs)
        return page_html

    async def fake_build_action(*_args, **_kwargs):
        return AnswerAction(
            question_num=1, kind="choice", selected_indices=(0,), record_type="single"
        )

    async def fake_post(*_args, **kwargs):
        captured.update(kwargs)
        return _FakeResponse(text=response_text)

    monkeypatch.setattr(wjx_http, "_load_wjx_page", fake_load)
    monkeypatch.setattr(wjx_http, "build_answer_action", fake_build_action)
    monkeypatch.setattr(wjx_http.http_client, "apost", fake_post)
    return config, state, captured, load_kwargs
