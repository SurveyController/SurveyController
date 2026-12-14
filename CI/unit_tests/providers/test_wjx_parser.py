from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from surveycore.providers.errors import SurveyNotOpenError
from surveycore.wjx.provider import parser as core_parser

from CI.unit_tests.providers.http_runtime_fakes import _FakeResponse
from software.providers.registry import parse_survey
from wjx.provider import parser as wjx_parser

_WJX_URL = "https://www.wjx.cn/vm/demo.aspx"


@pytest.mark.asyncio
async def test_parse_wjx_survey_propagates_status_page_error(patch_attrs) -> None:
    html = '<script>var nowTime = "2026-12-08 09:00:00";</script><div id="divstarttime" left="90"></div>'
    patch_attrs((wjx_parser.http_client, "aget", AsyncMock(return_value=_FakeResponse(text=html))))
    with pytest.raises(SurveyNotOpenError, match="预计开放时间") as exc:
        await wjx_parser.parse_wjx_survey_definition(_WJX_URL)
    assert exc.value.opens_at is not None
    assert exc.value.opens_at.isoformat() == "2026-12-08T09:01:30+08:00"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "html",
    [
        '<script>var nowTime = "2026-12-08 09:00:05";</script><div id="divstarttime" left="90"></div>',
        '<script>\nvar nowTime = "2026-12-08 09:00:05";\n</script><div id="divstarttime" left="90"></div>',
    ],
)
async def test_parse_wjx_not_open_computes_server_offset(patch_attrs, html: str) -> None:
    fixed_local = datetime(2026, 12, 8, 9, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_local if tz is None else fixed_local.astimezone(tz)

    patch_attrs(
        (wjx_parser, "datetime", _FixedDateTime),
        (wjx_parser.http_client, "aget", AsyncMock(return_value=_FakeResponse(text=html))),
    )
    with pytest.raises(SurveyNotOpenError) as exc:
        await wjx_parser.parse_wjx_survey_definition(_WJX_URL)
    assert isinstance(exc.value, wjx_parser._ScheduledSurveyError)
    assert exc.value.server_time_offset_seconds == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_parse_wjx_survey_returns_http_parse_result(patch_attrs) -> None:
    aget = AsyncMock(return_value=_FakeResponse(text="<script>var allowWeiXin = 1;</script>"))
    patch_attrs(
        (wjx_parser.http_client, "aget", aget),
        (
            core_parser,
            "parse_survey_questions_from_html",
            lambda _h: [{"num": 1, "title": "Q1", "type_code": "3"}],
        ),
        (core_parser, "extract_survey_title_from_html", lambda _h: "  标题  "),
    )
    result = await parse_survey(_WJX_URL)
    assert result.succeeded
    d = result.definition
    assert d is not None
    assert [(item.num, item.title, item.type_code) for item in d.questions] == [(1, "Q1", "3")]
    assert d.title == "标题" and d.allow_weixin is True
    assert aget.await_args is not None
    assert aget.await_args.kwargs.get("proxies") == {}


@pytest.mark.asyncio
async def test_parse_wjx_survey_raises_when_http_parse_result_is_empty(patch_attrs) -> None:
    patch_attrs(
        (
            wjx_parser.http_client,
            "aget",
            AsyncMock(return_value=_FakeResponse(text="<html><body>http-empty</body></html>")),
        ),
        (core_parser, "parse_survey_questions_from_html", lambda _h: []),
        (core_parser, "extract_survey_title_from_html", lambda _h: "HTTP 标题"),
        (wjx_parser.asyncio, "sleep", AsyncMock()),
    )
    with pytest.raises(RuntimeError, match=r"无法打开问卷链接.*http-empty"):
        await wjx_parser.parse_wjx_survey_definition(_WJX_URL)


@pytest.mark.asyncio
async def test_parse_wjx_survey_retries_when_http_page_is_temporarily_empty(patch_attrs) -> None:
    aget = AsyncMock(
        side_effect=[
            _FakeResponse(text="<html><body>temp-empty</body></html>"),
            _FakeResponse(text="<html><body>ok</body></html>"),
        ]
    )
    sleep = AsyncMock()
    patch_attrs(
        (wjx_parser.http_client, "aget", aget),
        (
            core_parser,
            "parse_survey_questions_from_html",
            lambda html: (
                [] if "temp-empty" in html else [{"num": 1, "title": "Q1", "type_code": "3"}]
            ),
        ),
        (core_parser, "extract_survey_title_from_html", lambda _h: "标题"),
        (wjx_parser.asyncio, "sleep", sleep),
    )
    d = await wjx_parser.parse_wjx_survey_definition(_WJX_URL)
    assert [q.title for q in d.questions] == ["Q1"] and d.title == "标题" and d.allow_weixin is None
    assert aget.await_count == 2
    sleep.assert_awaited_once_with(wjx_parser._PARSE_RETRY_DELAY_SECONDS)


@pytest.mark.asyncio
async def test_parse_wjx_survey_surfaces_http_error_directly(patch_attrs) -> None:
    patch_attrs(
        (wjx_parser.http_client, "aget", AsyncMock(side_effect=RuntimeError("http failed")))
    )
    with pytest.raises(RuntimeError, match="无法获取问卷网页：http failed"):
        await wjx_parser.parse_wjx_survey_definition(_WJX_URL)


@pytest.mark.asyncio
async def test_multilevel_options_use_client_http_and_keep_complete_paths(monkeypatch) -> None:
    calls = []

    async def fake_aget(url, **kwargs):
        calls.append((url, kwargs))
        return _FakeResponse(text='<input id="hfLevelData" value="甲|---甲\n乙" />')

    monkeypatch.setattr(wjx_parser.http_client, "aget", fake_aget)
    q: dict[str, object] = {
        "num": 2,
        "provider_type": "multilevel_dropdown",
        "provider_page_raw": {"cid": ""},
    }
    await wjx_parser._load_multilevel_options(
        [q], "<script>var activityId = 123;</script>", _WJX_URL
    )
    assert calls[0][0] == "https://www.wjx.cn/joinnew/setmenuselnew.aspx"
    assert calls[0][1]["params"] == {"activityid": "123", "ct": "5", "pos": "2"}
    assert q["option_texts"] == ["甲‐乙"] and q["options"] == 1
    assert isinstance(q["provider_page_raw"], dict)
    assert q["provider_page_raw"]["submit_values"] == ["甲‐乙"]
