from __future__ import annotations

from typing import Any, Dict, List, Tuple

from surveycore.credamo.provider.parser import (
    CredamoParseError,
    _attach_credamo_logic,
    _normalize_question,
    _raw_to_normalized_input,
    _survey_title,
)

from software.core.config.user_agents import DEFAULT_USER_AGENT

from .http_runtime import (
    _CredamoHttpSession,
    _fetch_detail,
    _iter_raw_questions,
    _noauth_short_url,
    _numbered_raw_questions,
    _origin_from_url,
    _raw_question_type,
    _request_headers,
    _short_url_from_url,
)


async def parse_credamo_survey(url: str) -> Tuple[List[Dict[str, Any]], str]:
    origin = _origin_from_url(url)
    short_url = _noauth_short_url(_short_url_from_url(url))
    headers = _request_headers(origin=origin, short_url=short_url, user_agent=DEFAULT_USER_AGENT)
    async with _CredamoHttpSession() as session:
        detail_data = await _fetch_detail(
            session, origin=origin, short_url=short_url, headers=headers
        )

    raw_by_num = _numbered_raw_questions(_iter_raw_questions(detail_data))
    questions: List[Dict[str, Any]] = []
    for num, raw_question in raw_by_num.items():
        normalized = _normalize_question(
            _raw_to_normalized_input(raw_question, fallback_num=num), fallback_num=num
        )
        normalized["display_num"] = normalized["num"]
        normalized["num"] = num
        raw_type = _raw_question_type(raw_question)
        if raw_type not in {1, 2, 4, 6, 11}:
            normalized.update(
                type_code="0",
                is_description=False,
                unsupported=True,
                unsupported_reason=f"暂不支持见数题型：{raw_type}",
            )
        questions.append(normalized)
    if not questions:
        raise CredamoParseError("见数详情接口未返回可解析题目，请确认链接为免登录问卷且已开放")
    _attach_credamo_logic(questions, raw_by_num)
    return questions, _survey_title(detail_data)


__all__ = [
    "CredamoParseError",
    "parse_credamo_survey",
]
