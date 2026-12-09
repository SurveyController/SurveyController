from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from surveycore.providers.errors import SurveyNotOpenError
from surveycore.wjx.provider import parser as core_parser

from software.providers.registry import parse_survey
from wjx.provider import parser as wjx_parser


class _FakeHttpResponse:
    def __init__(self, html: str, *, should_raise: Exception | None = None) -> None:
        self.text = html
        self._should_raise = should_raise

    def raise_for_status(self) -> None:
        if self._should_raise is not None:
            raise self._should_raise


class WjxParserTests:
    @pytest.mark.asyncio
    async def test_parse_wjx_survey_propagates_status_page_error(self, patch_attrs) -> None:
        patch_attrs(
            (
                wjx_parser.http_client,
                "aget",
                AsyncMock(
                    return_value=_FakeHttpResponse(
                        '<script>var nowTime = "2026-12-08 09:00:00";</script>'
                        '<div id="divstarttime" left="90"></div>'
                    )
                ),
            ),
        )
        with pytest.raises(SurveyNotOpenError, match="预计开放时间") as exc:
            await wjx_parser.parse_wjx_survey_definition("https://www.wjx.cn/vm/demo.aspx")
        assert exc.value.opens_at.isoformat() == "2026-12-08T09:01:30+08:00"

    @pytest.mark.asyncio
    async def test_parse_wjx_not_open_computes_server_offset_when_nowtime_follows_script_tag(
        self, patch_attrs
    ) -> None:
        from datetime import datetime, timedelta, timezone

        beijing = timezone(timedelta(hours=8))
        fixed_local = datetime(2026, 12, 8, 9, 0, 0, tzinfo=beijing)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_local if tz is None else fixed_local.astimezone(tz)

        html_inline = (
            '<script>var nowTime = "2026-12-08 09:00:05";</script>'
            '<div id="divstarttime" left="90"></div>'
        )
        html_newline = (
            '<script>\nvar nowTime = "2026-12-08 09:00:05";\n</script>'
            '<div id="divstarttime" left="90"></div>'
        )
        patch_attrs(
            (wjx_parser, "datetime", _FixedDateTime),
            (
                wjx_parser.http_client,
                "aget",
                AsyncMock(
                    side_effect=[
                        _FakeHttpResponse(html_inline),
                        _FakeHttpResponse(html_newline),
                    ]
                ),
            ),
        )

        with pytest.raises(SurveyNotOpenError) as exc_inline:
            await wjx_parser.parse_wjx_survey_definition("https://www.wjx.cn/vm/demo.aspx")
        with pytest.raises(SurveyNotOpenError) as exc_newline:
            await wjx_parser.parse_wjx_survey_definition("https://www.wjx.cn/vm/demo.aspx")

        assert getattr(exc_inline.value, "server_time_offset_seconds") == pytest.approx(5.0)
        assert getattr(exc_newline.value, "server_time_offset_seconds") == pytest.approx(5.0)

    @pytest.mark.asyncio
    async def test_parse_wjx_survey_returns_http_parse_result(self, patch_attrs) -> None:
        aget = AsyncMock(return_value=_FakeHttpResponse("<script>var allowWeiXin = 1;</script>"))
        patch_attrs(
            (wjx_parser.http_client, "aget", aget),
            (
                core_parser,
                "parse_survey_questions_from_html",
                lambda _html: [{"num": 1, "title": "Q1", "type_code": "3"}],
            ),
            (core_parser, "extract_survey_title_from_html", lambda _html: "  标题  "),
        )
        result = await parse_survey("https://www.wjx.cn/vm/demo.aspx")
        assert result.succeeded
        definition = result.definition
        assert [(item.num, item.title, item.type_code) for item in definition.questions] == [
            (1, "Q1", "3")
        ]
        assert definition.title == "标题"
        assert definition.allow_weixin is True
        assert aget.await_args.kwargs.get("proxies") == {}

    @pytest.mark.asyncio
    async def test_parse_wjx_survey_raises_when_http_parse_result_is_empty(
        self, patch_attrs
    ) -> None:
        patch_attrs(
            (
                wjx_parser.http_client,
                "aget",
                AsyncMock(return_value=_FakeHttpResponse("<html><body>http-empty</body></html>")),
            ),
            (core_parser, "parse_survey_questions_from_html", lambda _html: []),
            (core_parser, "extract_survey_title_from_html", lambda _html: "HTTP 标题"),
            (wjx_parser.asyncio, "sleep", AsyncMock()),
        )
        with pytest.raises(RuntimeError, match="无法打开问卷链接.*http-empty"):
            await wjx_parser.parse_wjx_survey_definition("https://www.wjx.cn/vm/demo.aspx")

    @pytest.mark.asyncio
    async def test_parse_wjx_survey_retries_when_http_page_is_temporarily_empty(
        self, patch_attrs
    ) -> None:
        aget = AsyncMock(
            side_effect=[
                _FakeHttpResponse("<html><body>temp-empty</body></html>"),
                _FakeHttpResponse("<html><body>ok</body></html>"),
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
            (core_parser, "extract_survey_title_from_html", lambda _html: "标题"),
            (wjx_parser.asyncio, "sleep", sleep),
        )
        definition = await wjx_parser.parse_wjx_survey_definition("https://www.wjx.cn/vm/demo.aspx")
        assert [question.title for question in definition.questions] == ["Q1"]
        assert definition.title == "标题"
        assert definition.allow_weixin is None
        assert aget.await_count == 2
        sleep.assert_awaited_once_with(wjx_parser._PARSE_RETRY_DELAY_SECONDS)

    @pytest.mark.asyncio
    async def test_parse_wjx_survey_surfaces_http_error_directly(self, patch_attrs) -> None:
        patch_attrs(
            (wjx_parser.http_client, "aget", AsyncMock(side_effect=RuntimeError("http failed"))),
        )
        with pytest.raises(RuntimeError, match="无法获取问卷网页：http failed"):
            await wjx_parser.parse_wjx_survey_definition("https://www.wjx.cn/vm/demo.aspx")

    @pytest.mark.asyncio
    async def test_multilevel_options_use_client_http_and_keep_complete_paths(
        self, monkeypatch
    ) -> None:
        calls = []

        async def fake_aget(url, **kwargs):
            calls.append((url, kwargs))
            return SimpleNamespace(
                text='<input id="hfLevelData" value="甲|---甲\n乙" />',
                raise_for_status=lambda: None,
            )

        monkeypatch.setattr(wjx_parser.http_client, "aget", fake_aget)
        question = {
            "num": 2,
            "provider_type": "multilevel_dropdown",
            "provider_page_raw": {"cid": ""},
        }
        await wjx_parser._load_multilevel_options(
            [question], "<script>var activityId = 123;</script>", "https://www.wjx.cn/vm/demo.aspx"
        )
        assert calls[0][0] == "https://www.wjx.cn/joinnew/setmenuselnew.aspx"
        assert calls[0][1]["params"] == {"activityid": "123", "ct": "5", "pos": "2"}
        assert question["option_texts"] == ["甲‐乙"]
        assert question["options"] == 1
        assert question["provider_page_raw"]["submit_values"] == ["甲‐乙"]
