from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin

from surveycore.providers.common import SURVEY_PROVIDER_WJX
from surveycore.providers.contracts import SurveyDefinition, build_survey_definition
from surveycore.providers.errors import SurveyNotOpenError, SurveyProviderStatusError
from surveycore.wjx.provider.html_parser import (
    _normalize_html_text,
    extract_survey_title_from_html,
)
from surveycore.wjx.provider.multilevel import MULTILEVEL_DROPDOWN, parse_multilevel_options
from surveycore.wjx.provider.parser import (
    _PARSE_RETRY_ATTEMPTS,
    _PARSE_RETRY_DELAY_SECONDS,
    _build_unparseable_page_summary,
    _WjxStateFields,
)
from surveycore.wjx.provider.parser import (
    _extract_allow_weixin as _extract_allow_weixin,
)
from surveycore.wjx.provider.parser import (
    _parse_wjx_html as _parse_wjx_html,
)
from surveycore.wjx.provider.parser import (
    _raise_wjx_page_state_errors as _raise_wjx_page_state_errors,
)

import software.network.http as http_client
from software.network.http.defaults import DEFAULT_HTTP_HEADERS


async def _load_multilevel_options(questions: list[dict[str, Any]], html: str, url: str) -> None:
    targets = [q for q in questions if q.get("provider_type") == MULTILEVEL_DROPDOWN]
    if not targets:
        return
    scripts = "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", html, re.IGNORECASE | re.DOTALL))
    activity = re.search(r"\bvar\s+activityId\s*=\s*(?:DecodeId\((\d+)\)|(\d+))", scripts)
    if activity is None:
        raise ValueError("问卷星多级下拉缺少 activityId")
    if activity.group(1):
        decoder = re.search(
            r"function\s+DecodeId\([^)]*\)\s*\{\s*return\s+\w+\s*\^\s*(\d+)",
            scripts,
        )
        if decoder is None:
            raise ValueError("问卷星多级下拉无法解析 activityId")
        activity_id = int(activity.group(1)) ^ int(decoder.group(1))
    else:
        activity_id = int(activity.group(2))
    endpoint = urljoin(url, "/joinnew/setmenuselnew.aspx")
    headers = {**DEFAULT_HTTP_HEADERS, "Referer": url}

    async def _fetch_one(question: dict[str, Any]) -> None:
        metadata = question.get("provider_page_raw") or {}
        params = {
            "activityid": str(activity_id),
            "ct": "5",
            "pos": str(question["num"]),
        }
        cid = str(metadata.get("cid") or "")
        if cid:
            params["cid"] = cid
        response = await http_client.aget(
            endpoint,
            params=params,
            headers=headers,
            timeout=12,
            proxies={},
        )
        response.raise_for_status()
        options = parse_multilevel_options(response.text, encoded=bool(cid))
        question["option_texts"] = options.pop("option_texts")
        question["options"] = len(question["option_texts"])
        metadata.update(options)
        question["provider_page_raw"] = metadata

    if len(targets) == 1:
        await _fetch_one(targets[0])
    else:
        await asyncio.gather(*(_fetch_one(question) for question in targets))


_BEIJING_TIME = timezone(timedelta(hours=8))


def _extract_server_now_time(html: str) -> datetime | None:
    fields = _WjxStateFields()
    fields.feed(html or "")
    fields.close()
    if not fields.now_time:
        return None
    return datetime.fromisoformat(fields.now_time).replace(tzinfo=_BEIJING_TIME)


class _ScheduledSurveyError(SurveyNotOpenError):
    server_time_offset_seconds: float
    survey_title: str
    allow_weixin: bool | None


def _attach_not_open_metadata(exc: SurveyNotOpenError, html: str) -> SurveyNotOpenError:
    server_offset_seconds = 0.0
    try:
        server_time = _extract_server_now_time(html)
        if server_time is not None:
            local_now = datetime.now(_BEIJING_TIME)
            server_offset_seconds = (server_time - local_now).total_seconds()
    except Exception:
        server_offset_seconds = 0.0
    title = ""
    try:
        title = _normalize_html_text(extract_survey_title_from_html(html) or "")
    except Exception:
        title = ""
    scheduled = _ScheduledSurveyError(*exc.args, opens_at=exc.opens_at)
    scheduled.server_time_offset_seconds = server_offset_seconds
    scheduled.survey_title = title
    scheduled.allow_weixin = _extract_allow_weixin(html)
    return scheduled


async def parse_wjx_survey_definition(url: str) -> SurveyDefinition:
    html = ""
    try:
        for attempt in range(1, _PARSE_RETRY_ATTEMPTS + 1):
            resp = await http_client.aget(url, timeout=12, headers=DEFAULT_HTTP_HEADERS, proxies={})
            resp.raise_for_status()
            html = resp.text
            info, title = _parse_wjx_html(html)
            if info:
                await _load_multilevel_options(info, html, url)
                return build_survey_definition(
                    SURVEY_PROVIDER_WJX,
                    _normalize_html_text(title) if title else "",
                    info,
                    allow_weixin=_extract_allow_weixin(html),
                )
            if attempt >= _PARSE_RETRY_ATTEMPTS:
                break
            summary = _build_unparseable_page_summary(html)
            logging.warning(
                "问卷星解析命中临时空页面，准备重试 | url=%r | attempt=%s/%s | summary=%s",
                url,
                attempt,
                _PARSE_RETRY_ATTEMPTS,
                summary,
            )
            await asyncio.sleep(_PARSE_RETRY_DELAY_SECONDS)
    except SurveyNotOpenError as exc:
        raise _attach_not_open_metadata(exc, html) from None
    except SurveyProviderStatusError:
        raise
    except Exception as exc:
        if getattr(exc, "winerror", None) == 10013:
            raise RuntimeError(f"无法获取问卷网页：WinError 10013：{exc}") from exc
        raise RuntimeError(f"无法获取问卷网页：{exc}") from exc
    summary = _build_unparseable_page_summary(html)
    raise RuntimeError(f"无法打开问卷链接，HTTP 页面未返回可解析题目：{summary}")


__all__ = ["parse_wjx_survey_definition"]
