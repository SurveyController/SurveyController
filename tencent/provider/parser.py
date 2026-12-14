from __future__ import annotations

import logging
import time

from surveycore.providers.errors import SurveyProviderStatusError, SurveyStoppedError
from surveycore.tencent.provider.parser import (
    _QQ_HTTP_LOCALES,
    _QQ_QUESTIONS_CODE_NOT_OPEN,
    _QQ_SURVEY_STATUS_STOPPED,
    QQ_PROVIDER_TYPE_TO_INTERNAL,
    QQ_SUPPORTED_PROVIDER_TYPES,
    _build_qq_parse_result,
    _build_qq_survey_page_url,
    _ensure_qq_api_ok,
    _extract_qq_identifiers,
    _is_qq_login_required_error,
    _is_qq_login_required_response,
    _is_qq_login_required_url,
    _qq_not_open_error,
    _raise_if_qq_login_required,
    _raise_qq_login_required,
)

import software.network.http as http_client
from software.network.http.client_policy import Proxies
from software.network.http.defaults import DEFAULT_HTTP_HEADERS


def _build_qq_api_headers(page_url: str) -> dict[str, str]:
    return {
        **DEFAULT_HTTP_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://wj.qq.com",
        "Referer": page_url,
    }


async def _request_qq_api(
    survey_id: str,
    endpoint: str,
    *,
    hash_value: str,
    headers: dict[str, str],
    extra_params: dict[str, str] | None = None,
    proxies: Proxies = None,
) -> dict[str, object]:
    params: dict[str, str] = {
        "_": str(int(time.time() * 1000)),
        "hash": hash_value,
        **(extra_params or {}),
    }
    response = await http_client.aget(
        f"https://wj.qq.com/api/v2/respondent/surveys/{survey_id}/{endpoint}",
        params=params,
        headers=headers,
        timeout=15,
        proxies={} if proxies is None else proxies,
    )
    if _is_qq_login_required_response(response):
        _raise_qq_login_required()
    response.raise_for_status()
    try:
        payload = response.json()
    except Exception as exc:
        if _is_qq_login_required_response(response):
            _raise_qq_login_required()
        raise RuntimeError(f"腾讯问卷接口返回了无法解析的响应：{endpoint}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"腾讯问卷接口返回了非对象响应：{endpoint}")
    if _is_qq_login_required_error(payload):
        _raise_qq_login_required()
    return payload


async def _fetch_qq_locale_payload(
    survey_id: str, hash_value: str, headers: dict[str, str], locale: str
) -> tuple[dict[str, object], list[dict[str, object]]]:
    meta_data = _ensure_qq_api_ok(
        await _request_qq_api(
            survey_id,
            "meta",
            hash_value=hash_value,
            headers=headers,
            extra_params={"locale": locale},
        ),
        f"meta?locale={locale}",
    )
    status = meta_data.get("status")
    if type(status) is int and status == _QQ_SURVEY_STATUS_STOPPED:
        raise SurveyStoppedError("腾讯问卷已停止收集")

    questions_data = _ensure_qq_api_ok(
        await _request_qq_api(
            survey_id,
            "questions",
            hash_value=hash_value,
            headers=headers,
            extra_params={"locale": locale},
        ),
        f"questions?locale={locale}",
    )
    code = questions_data.get("code")
    if type(code) is int and code == _QQ_QUESTIONS_CODE_NOT_OPEN:
        raise _qq_not_open_error(meta_data.get("started_on"))
    questions = questions_data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise RuntimeError(f"腾讯问卷题目接口未返回可解析的题目数据（locale={locale}）")
    return meta_data, questions


async def _fetch_qq_survey_via_http(
    survey_id: str, hash_value: str
) -> tuple[list[dict[str, object]], str]:
    headers = _build_qq_api_headers(_build_qq_survey_page_url(survey_id, hash_value))
    _ensure_qq_api_ok(
        await _request_qq_api(survey_id, "session", hash_value=hash_value, headers=headers),
        "session",
    )
    last_error: Exception | None = None
    for locale in _QQ_HTTP_LOCALES:
        try:
            meta_data, questions = await _fetch_qq_locale_payload(
                survey_id, hash_value, headers, locale
            )
            return _build_qq_parse_result(
                questions,
                raw_title=meta_data.get("title") or "",
                empty_error_message=f"腾讯问卷解析结果为空（locale={locale}）",
                raw_rule=meta_data.get("rule"),
            )
        except SurveyProviderStatusError:
            raise
        except Exception as exc:
            _raise_if_qq_login_required(exc)
            last_error = exc
    raise RuntimeError(
        f"腾讯问卷 HTTP 解析失败：{last_error or '未获得可用 locale'}"
    ) from last_error


async def parse_qq_survey(url: str) -> tuple[list[dict[str, object]], str]:
    if _is_qq_login_required_url(url):
        _raise_qq_login_required()
    survey_id, hash_value = _extract_qq_identifiers(url)
    try:
        return await _fetch_qq_survey_via_http(survey_id, hash_value)
    except SurveyProviderStatusError:
        raise
    except Exception as exc:
        _raise_if_qq_login_required(exc)
        logging.exception("腾讯问卷 HTTP 解析失败，url=%r", url)
        message = str(exc or "").strip() or "腾讯问卷 HTTP 解析失败"
        if not message.startswith("腾讯问卷 HTTP 解析失败："):
            message = f"腾讯问卷 HTTP 解析失败：{message}"
        raise RuntimeError(message) from exc


__all__ = ["QQ_PROVIDER_TYPE_TO_INTERNAL", "QQ_SUPPORTED_PROVIDER_TYPES", "parse_qq_survey"]
