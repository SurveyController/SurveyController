from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from surveycore.wjx.provider import parser as core_parser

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
                    return_value=_FakeHttpResponse("<html><body>问卷已暂停，不能填写</body></html>")
                ),
            ),
        )
        with pytest.raises(wjx_parser.SurveyPausedError, match="问卷已暂停"):
            await wjx_parser.parse_wjx_survey("https://www.wjx.cn/vm/demo.aspx")

    @pytest.mark.asyncio
    async def test_parse_wjx_survey_returns_http_parse_result(self, patch_attrs) -> None:
        aget = AsyncMock(return_value=_FakeHttpResponse("<html><body>ok</body></html>"))
        patch_attrs(
            (wjx_parser.http_client, "aget", aget),
            (
                core_parser,
                "parse_survey_questions_from_html",
                lambda _html: [{"num": 1, "title": "Q1", "type_code": "3"}],
            ),
            (core_parser, "extract_survey_title_from_html", lambda _html: "  标题  "),
        )
        info, title = await wjx_parser.parse_wjx_survey("https://www.wjx.cn/vm/demo.aspx")
        assert info == [{"num": 1, "title": "Q1", "type_code": "3"}]
        assert title == "标题"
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
            await wjx_parser.parse_wjx_survey("https://www.wjx.cn/vm/demo.aspx")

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
        info, title = await wjx_parser.parse_wjx_survey("https://www.wjx.cn/vm/demo.aspx")
        assert info == [{"num": 1, "title": "Q1", "type_code": "3"}]
        assert title == "标题"
        assert aget.await_count == 2
        sleep.assert_awaited_once_with(wjx_parser._PARSE_RETRY_DELAY_SECONDS)

    @pytest.mark.asyncio
    async def test_parse_wjx_survey_surfaces_http_error_directly(self, patch_attrs) -> None:
        patch_attrs(
            (wjx_parser.http_client, "aget", AsyncMock(side_effect=RuntimeError("http failed"))),
        )
        with pytest.raises(RuntimeError, match="无法获取问卷网页：http failed"):
            await wjx_parser.parse_wjx_survey("https://www.wjx.cn/vm/demo.aspx")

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
