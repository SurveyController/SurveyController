from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from surveycore.providers.answering import AnswerAction
from surveycore.providers.errors import SurveyNotOpenError, SurveyStoppedError
from surveycore.providers.http_logic import build_http_logic_plan

from software.providers.contracts import ProviderErrorCategory
from software.providers.registry import parse_survey
from tencent.provider import parser as qq_parser


class _FakeHttpResponse:
    def __init__(
        self,
        *,
        json_payload=None,
        text: str = "",
        url: str = "https://wj.qq.com/api/demo",
        headers=None,
        history=None,
        should_raise: Exception | None = None,
    ) -> None:
        self._json_payload = json_payload
        self.text = text
        self.url = url
        self.headers = headers or {}
        self.history = history or []
        self._should_raise = should_raise

    def raise_for_status(self) -> None:
        if self._should_raise is not None:
            raise self._should_raise

    def json(self):
        if isinstance(self._json_payload, Exception):
            raise self._json_payload
        return self._json_payload


class TencentParserTests:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("selected, expected", [(0, [1, 2, 3]), (1, [1, 3])])
    async def test_qq_meta_rule_reaches_client_logic_plan(
        self, monkeypatch, selected, expected
    ) -> None:
        rule = {
            "version": "3.0",
            "model": [
                {
                    "type": "ConditionStatement",
                    "condition": [{"condition": {"subjects": ["q1::o1"], "action": "selectOn"}}],
                    "expects": [{"action": "ShowAction", "objects": ["q2"]}],
                }
            ],
        }
        payloads = {
            "session": {},
            "meta": {"title": "样卷", "rule": json.dumps(rule)},
            "questions": {
                "questions": [
                    {
                        "id": "q1",
                        "type": "radio",
                        "options": [{"id": "o1", "text": "是"}, {"id": "o2", "text": "否"}],
                    },
                    {"id": "q2", "type": "text", "title": "仅选择是时显示"},
                    {"id": "q3", "type": "text", "title": "始终显示"},
                ]
            },
        }

        async def fetch(_survey_id, endpoint, **_kwargs):
            return {"code": "OK", "data": payloads[endpoint]}

        async def answer(question):
            return AnswerAction(question_num=question.num, selected_indices=(selected,))

        monkeypatch.setattr(qq_parser, "_request_qq_api", fetch)
        result = await parse_survey("https://wj.qq.com/s2/123/hash/")
        assert result.succeeded
        plan = await build_http_logic_plan(result.definition.questions, build_action=answer)
        assert [action.question_num for action in plan.actions] == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stopped", [False, True])
    async def test_qq_survey_status_is_terminal(self, monkeypatch, stopped) -> None:
        request = AsyncMock(
            side_effect=[
                {"code": "OK", "data": {}},
                {"code": "OK", "data": {"started_on": 1796691600, "status": 3 if stopped else 2}},
                {"code": "OK", "data": {"code": 20001}},
            ]
        )
        monkeypatch.setattr(qq_parser, "_request_qq_api", request)
        result = await parse_survey("https://wj.qq.com/s2/123/hash/")

        assert result.failure.category == ProviderErrorCategory.UNAVAILABLE
        error = result.failure.exception
        if stopped:
            assert isinstance(error, SurveyStoppedError)
            assert request.await_count == 2
        else:
            assert isinstance(error, SurveyNotOpenError)
            assert error.opens_at.isoformat() == "2026-12-08T09:00:00+08:00"
            assert request.await_count == 3

    @pytest.mark.asyncio
    async def test_request_qq_api_raises_on_invalid_json_and_non_dict_payload(
        self, patch_attrs
    ) -> None:
        bad_json_response = _FakeHttpResponse(json_payload=ValueError("bad json"), text="not login")
        bad_json_aget = AsyncMock(return_value=bad_json_response)
        patch_attrs((qq_parser.http_client, "aget", bad_json_aget))

        with pytest.raises(RuntimeError, match="无法解析的响应：meta"):
            await qq_parser._request_qq_api("123", "meta", hash_value="hash", headers={})
        assert bad_json_aget.await_args.kwargs.get("proxies") == {}

        non_dict_response = _FakeHttpResponse(json_payload=["bad"])
        non_dict_aget = AsyncMock(return_value=non_dict_response)
        patch_attrs((qq_parser.http_client, "aget", non_dict_aget))

        with pytest.raises(RuntimeError, match="非对象响应：questions"):
            await qq_parser._request_qq_api("123", "questions", hash_value="hash", headers={})
        assert non_dict_aget.await_args.kwargs.get("proxies") == {}

    @pytest.mark.asyncio
    async def test_parse_qq_survey_returns_supported_ratings_after_locale_retry(
        self, patch_attrs
    ) -> None:
        calls: list[str] = []

        async def fake_request(_survey_id, endpoint, *, hash_value, headers, extra_params=None):
            _ = hash_value, headers
            locale = (extra_params or {}).get("locale")
            calls.append(f"{endpoint}:{locale or ''}")
            if endpoint == "session":
                return {"code": "OK", "data": {}}
            if endpoint == "meta" and locale == "zhs":
                return {"code": "FAIL", "data": {}}
            if endpoint == "questions" and locale == "zht":
                return {"code": "OK", "data": {"questions": []}}
            if endpoint == "meta" and locale == "zh":
                return {"code": "OK", "data": {"title": "腾讯问卷标题 - 腾讯问卷"}}
            if endpoint == "questions" and locale == "zh":
                return {
                    "code": "OK",
                    "data": {
                        "questions": [
                            {
                                "id": "q1",
                                "type": "star",
                                "title": "综合满意度",
                                "star_num": 3,
                                "revert_sort": True,
                                "page_id": "p1",
                                "page": 1,
                            },
                            {
                                "id": "q2",
                                "type": "matrix_star",
                                "title": "矩阵满意度",
                                "sub_titles": [{"id": "g1", "text": "服务态度"}],
                                "star_num": 3,
                                "page_id": "p1",
                                "page": 1,
                            },
                        ]
                    },
                }
            return {"code": "OK", "data": {}}

        patch_attrs((qq_parser, "_request_qq_api", fake_request))

        info, title = await qq_parser.parse_qq_survey("https://wj.qq.com/s2/123/hash/")

        assert title == "腾讯问卷标题 - 腾讯问卷"
        assert [question["provider_question_id"] for question in info] == ["q1", "q2"]
        assert [question["type_code"] for question in info] == ["5", "6"]
        assert [question["unsupported"] for question in info] == [False, False]
        assert info[0]["option_texts"] == ["3", "2", "1"]
        assert info[1]["row_texts"] == ["服务态度"]
        assert "questions:zht" in calls
        assert calls[-1] == "questions:zh"

    @pytest.mark.asyncio
    async def test_parse_qq_survey_does_not_repeat_http_failure_prefix(self, patch_attrs) -> None:
        message = "腾讯问卷 HTTP 解析失败：未返回题目"

        async def fake_fetch(*_args, **_kwargs):
            raise RuntimeError(message)

        patch_attrs((qq_parser, "_fetch_qq_survey_via_http", fake_fetch))

        with pytest.raises(RuntimeError) as failure:
            await qq_parser.parse_qq_survey("https://wj.qq.com/s2/123/hash/")

        assert str(failure.value) == message

    @pytest.mark.asyncio
    async def test_parse_qq_survey_rejects_login_url(self) -> None:
        with pytest.raises(RuntimeError, match="需要登录"):
            await qq_parser.parse_qq_survey("https://wj.qq.com/r/login.html")

    @pytest.mark.asyncio
    async def test_parse_qq_survey_login_required_http_error_is_terminal(self, patch_attrs) -> None:
        patch_attrs(
            (
                qq_parser,
                "_fetch_qq_survey_via_http",
                AsyncMock(side_effect=RuntimeError("need login")),
            ),
        )

        with pytest.raises(RuntimeError, match="需要登录"):
            await qq_parser.parse_qq_survey("https://wj.qq.com/s2/123/hash/")

    @pytest.mark.asyncio
    async def test_parse_qq_survey_http_failure_is_terminal(self, patch_attrs) -> None:
        patch_attrs(
            (
                qq_parser,
                "_fetch_qq_survey_via_http",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("http failed")),
            ),
        )

        with pytest.raises(RuntimeError, match="腾讯问卷 HTTP 解析失败：http failed"):
            await qq_parser.parse_qq_survey("https://wj.qq.com/s2/123/hash/")
