from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from surveycore.providers.answering import AnswerAction
from surveycore.providers.errors import SurveyNotOpenError, SurveyStoppedError
from surveycore.providers.http_logic import build_http_logic_plan

from CI.unit_tests.providers.http_runtime_fakes import _FakeResponse
from software.providers.contracts import ProviderErrorCategory
from software.providers.registry import parse_survey
from tencent.provider import parser as qq_parser

_QQ_URL = "https://wj.qq.com/s2/123/hash/"


@pytest.mark.asyncio
@pytest.mark.parametrize("selected, expected", [(0, [1, 2, 3]), (1, [1, 3])])
async def test_qq_meta_rule_reaches_client_logic_plan(monkeypatch, selected, expected) -> None:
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

    async def fetch(_sid, endpoint, **_kwargs):
        return {"code": "OK", "data": payloads[endpoint]}

    async def answer(question):
        return AnswerAction(question_num=question.num, selected_indices=(selected,))

    monkeypatch.setattr(qq_parser, "_request_qq_api", fetch)
    result = await parse_survey(_QQ_URL)
    assert result.succeeded
    assert result.definition is not None
    plan = await build_http_logic_plan(result.definition.questions, build_action=answer)
    assert [a.question_num for a in plan.actions] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped", [False, True])
async def test_qq_survey_status_is_terminal(monkeypatch, stopped) -> None:
    request = AsyncMock(
        side_effect=[
            {"code": "OK", "data": {}},
            {"code": "OK", "data": {"started_on": 1796691600, "status": 3 if stopped else 2}},
            {"code": "OK", "data": {"code": 20001}},
        ]
    )
    monkeypatch.setattr(qq_parser, "_request_qq_api", request)
    result = await parse_survey(_QQ_URL)
    assert result.failure is not None
    assert result.failure.category == ProviderErrorCategory.UNAVAILABLE
    err = result.failure.exception
    if stopped:
        assert isinstance(err, SurveyStoppedError) and request.await_count == 2
    else:
        assert isinstance(err, SurveyNotOpenError)
        assert err.opens_at is not None
        assert err.opens_at.isoformat() == "2026-12-08T09:00:00+08:00"
        assert request.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("endpoint", "response", "pattern"),
    [
        (
            "meta",
            _FakeResponse(payload=ValueError("bad json"), text="not login"),
            "无法解析的响应：meta",
        ),
        ("questions", _FakeResponse(payload=["bad"]), "非对象响应：questions"),
    ],
)
async def test_request_qq_api_raises_on_invalid_payload(
    patch_attrs, endpoint, response, pattern
) -> None:
    aget = AsyncMock(return_value=response)
    patch_attrs((qq_parser.http_client, "aget", aget))
    with pytest.raises(RuntimeError, match=pattern):
        await qq_parser._request_qq_api("123", endpoint, hash_value="hash", headers={})
    assert aget.await_args is not None
    assert aget.await_args.kwargs.get("proxies") == {}


@pytest.mark.asyncio
async def test_parse_qq_survey_returns_supported_ratings_after_locale_retry(patch_attrs) -> None:
    calls: list[str] = []

    async def fake_request(_sid, endpoint, *, hash_value, headers, extra_params=None):
        _ = hash_value, headers
        locale = (extra_params or {}).get("locale")
        calls.append(f"{endpoint}:{locale or ''}")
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
    info, title = await qq_parser.parse_qq_survey(_QQ_URL)
    assert title == "腾讯问卷标题 - 腾讯问卷"
    assert [q["provider_question_id"] for q in info] == ["q1", "q2"]
    assert [q["type_code"] for q in info] == ["5", "6"]
    assert [q["unsupported"] for q in info] == [False, False]
    assert info[0]["option_texts"] == ["3", "2", "1"]
    assert info[1]["row_texts"] == ["服务态度"]
    assert "questions:zht" in calls and calls[-1] == "questions:zh"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "side_effect", "expected"),
    [
        ("https://wj.qq.com/r/login.html", None, "需要登录"),
        (
            _QQ_URL,
            RuntimeError("腾讯问卷 HTTP 解析失败：未返回题目"),
            "^腾讯问卷 HTTP 解析失败：未返回题目$",
        ),
        (_QQ_URL, RuntimeError("need login"), "需要登录"),
        (_QQ_URL, RuntimeError("http failed"), "腾讯问卷 HTTP 解析失败：http failed"),
    ],
)
async def test_parse_qq_survey_terminal_errors(patch_attrs, url, side_effect, expected) -> None:
    if side_effect is not None:
        patch_attrs((qq_parser, "_fetch_qq_survey_via_http", AsyncMock(side_effect=side_effect)))
    with pytest.raises(RuntimeError, match=expected):
        await qq_parser.parse_qq_survey(url)
