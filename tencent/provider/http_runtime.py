from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import Mapping

from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.core.modes.duration_control import sample_answer_duration_seconds
from surveycore.core.psychometrics.joint_optimizer import CombinedPsychometricPlan
from surveycore.core.psychometrics.psychometric import DimensionPsychometricPlan
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.http_logic import build_http_logic_plan
from surveycore.providers.http_progress import update_http_submit_step
from surveycore.tencent.provider.http_runtime import (
    QqSubmitResult,
    _extract_answer_session_state,
    _normalize_submit_questions,
    _proxy_arg,
    _question_answer,
    _raw_questions_by_id,
    _submit_response_answer_hash,
    classify_qq_submit_payload,
)
from surveycore.tencent.provider.http_runtime import (
    _raise_qq_submit_failed as _raise_qq_submit_failed_legacy,
)

import software.network.http as http_client
from software.core.ai.batch_runtime import (
    assert_no_ai_placeholders_in_actions,
    prefill_ai_answers_for_questions,
    prefill_and_record_changes,
    record_ai_aware_answer_action,
)
from software.core.config.codec import UserAgentProfile
from software.core.config.user_agents import DEFAULT_USER_AGENT
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http.client_policy import Proxies
from software.network.http.defaults import DEFAULT_HTTP_HEADERS
from software.network.http.submission import post_submission
from software.network.session_policy import mark_submit_proxy_success
from software.providers.contracts import SubmitProxyLeaseFactory
from software.providers.http_runtime_base import (
    is_stopped,
    raise_submission_rejected,
    resolve_submit_proxy,
    validate_supported_questions,
)
from tencent.provider.answering_builders import build_answer_action
from tencent.provider.parser import (
    _build_qq_api_headers,
    _build_qq_survey_page_url,
    _ensure_qq_api_ok,
    _extract_qq_identifiers,
    _request_qq_api,
)


def _raise_qq_submit_failed(payload: Mapping[str, object]) -> None:
    raise_submission_rejected(_raise_qq_submit_failed_legacy, payload)


def _headers(page_url: str, user_agent: str | None = None) -> dict[str, str]:
    return {
        **_build_qq_api_headers(page_url),
        "User-Agent": str(user_agent or "").strip() or DEFAULT_USER_AGENT,
    }


async def _fetch_submit_source(
    survey_id: str, hash_value: str, *, headers: dict[str, str], proxies: Proxies
) -> tuple[str, dict[str, object], list[dict[str, object]]]:
    session_data = _ensure_qq_api_ok(
        await _request_qq_api(
            survey_id, "session", hash_value=hash_value, headers=headers, proxies=proxies
        ),
        "session",
    )
    answer_session_id = str(session_data.get("answer_session_id") or "").strip()
    if answer_session_id:
        headers["X-Answer-Session"] = answer_session_id
    questions_data = _ensure_qq_api_ok(
        await _request_qq_api(
            survey_id,
            "questions",
            hash_value=hash_value,
            headers=headers,
            extra_params={"locale": "zhs"},
            proxies=proxies,
        ),
        "questions",
    )
    raw_questions = questions_data.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise RuntimeError("腾讯问卷题目接口未返回可提交题目")
    return answer_session_id, session_data, raw_questions


async def _confirm_qq_submit_persisted(
    survey_id: str,
    hash_value: str,
    *,
    headers: dict[str, str],
    proxies: Proxies,
    answer_session_id: str,
    initial_session_data: Mapping[str, object],
    submit_payload: Mapping[str, object],
) -> None:
    if not _submit_response_answer_hash(submit_payload):
        raise RuntimeError("腾讯问卷提交返回缺少 answer_hash，无法确认服务端是否已收录")
    if not answer_session_id:
        return
    initial_submitted_at, initial_answer_id = _extract_answer_session_state(initial_session_data)
    verify_headers = {**headers, "X-Answer-Session": answer_session_id}
    for attempt in range(3):
        session_data = _ensure_qq_api_ok(
            await _request_qq_api(
                survey_id,
                "session",
                hash_value=hash_value,
                headers=verify_headers,
                proxies=proxies,
            ),
            "session",
        )
        last_submitted_at, last_answer_id = _extract_answer_session_state(session_data)
        if last_submitted_at > initial_submitted_at or (
            last_answer_id > 0 and last_answer_id != initial_answer_id
        ):
            return
        if attempt < 2:
            await asyncio.sleep(0.2)
    raise RuntimeError("腾讯问卷提交后未确认到服务端已记录答案")


async def brush_qq_http(
    config: ExecutionConfig,
    ctx: ExecutionState,
    *,
    stop_signal: StopSignalLike | None = None,
    thread_name: str = "",
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None = None,
    proxy_address: str | None = None,
    user_agent: str | None = None,
    user_agent_profile: UserAgentProfile | None = None,
    submit_proxy_lease_factory: SubmitProxyLeaseFactory | None = None,
) -> bool:
    _ = user_agent_profile
    if is_stopped(stop_signal):
        return False
    try:
        survey_id, hash_value = _extract_qq_identifiers(config.url)
        page_url = _build_qq_survey_page_url(survey_id, hash_value)
        headers = _headers(page_url, user_agent)
        answer_session_id, session_data, raw_questions = await _fetch_submit_source(
            survey_id, hash_value, headers=headers, proxies={}
        )
        raw_by_id = _raw_questions_by_id(raw_questions)
        questions = _normalize_submit_questions(config, raw_questions)

        await update_http_submit_step(ctx, thread_name, "生成答案")
        if not validate_supported_questions(questions, "腾讯问卷", stop_signal):
            return False

        async def _build_action(question: SurveyQuestionMeta) -> AnswerAction | None:
            if is_stopped(stop_signal):
                return None
            action = await build_answer_action(
                None,
                question,
                ctx,
                psycho_plan=psycho_plan,
                thread_name=thread_name,
                allow_ai_placeholder=True,
            )
            if action is not None:
                record_ai_aware_answer_action(ctx, action, thread_name)
            return action

        actions = list((await build_http_logic_plan(questions, build_action=_build_action)).actions)
        await prefill_and_record_changes(
            questions, actions, ctx, thread_name, prefill_ai_answers_for_questions
        )
        assert_no_ai_placeholders_in_actions(actions, provider_label="腾讯问卷")
        action_by_question_id = {
            qid: action for action in actions if (qid := str(action.question_id or "").strip())
        }
        if not action_by_question_id:
            raise RuntimeError("腾讯问卷没有生成可提交答案")

        page_questions: OrderedDict[str, list[dict[str, object]]] = OrderedDict()
        for raw_question in raw_questions:
            if is_stopped(stop_signal):
                return False
            question_id = (
                str(raw_question.get("id") or "").strip()
                if isinstance(raw_question, Mapping)
                else ""
            )
            action = action_by_question_id.get(question_id)
            if not question_id or action is None:
                continue
            raw_source = raw_by_id.get(question_id, raw_question)
            page_id = str(
                (raw_source.get("page_id") if isinstance(raw_source, Mapping) else "") or ""
            ).strip()
            if not page_id:
                raise RuntimeError(f"腾讯问卷第{int(action.question_num or 0)}题缺少 page_id")
            page_questions.setdefault(page_id, []).append(_question_answer(raw_source, action))
        if not page_questions:
            raise RuntimeError("腾讯问卷没有生成可提交答案")

        try:
            duration = int(
                sample_answer_duration_seconds(
                    config.answer_duration_range_seconds,
                    survey_provider="qq",
                    default_unconfigured_seconds=90,
                )
                or 90
            )
        except Exception:
            duration = 90
        user_agent_value = str(user_agent or "").strip() or DEFAULT_USER_AGENT
        submit_body = {
            "survey_id": int(survey_id),
            "hash": hash_value,
            "answer_survey": {
                "duration": max(1, duration),
                "ua": user_agent_value,
                "referrer": "",
                "uid": str(uuid.uuid4()),
                "sid": str(uuid.uuid4()),
                "openid": "",
                "latitude": None,
                "longitude": None,
                "is_update": False,
                "locale": "zhs",
                "pages": [
                    {"id": page_id, "questions": questions_on_page}
                    for page_id, questions_on_page in page_questions.items()
                ],
            },
        }
        if not bool(getattr(config, "submit_enabled", True)):
            logging.info("腾讯问卷 HTTP 单测已生成答案，未提交。")
            return True

        submit_headers = {
            **DEFAULT_HTTP_HEADERS,
            "User-Agent": user_agent_value,
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": "https://wj.qq.com",
            "Referer": page_url,
            **({"X-Answer-Session": answer_session_id} if answer_session_id else {}),
        }
        await update_http_submit_step(ctx, thread_name, "提交问卷")
        proceed, submit_proxy_address, proxy_expire_ts = await resolve_submit_proxy(
            config, proxy_address, submit_proxy_lease_factory, stop_signal
        )
        if not proceed:
            return False
        response = await post_submission(
            http_client.apost,
            f"https://wj.qq.com/api/v2/respondent/surveys/{survey_id}/answers",
            params={
                "pv_uid": str(uuid.uuid4()),
                "hash": hash_value,
                "_": str(int(time.time() * 1000)),
            },
            json=submit_body,
            headers=submit_headers,
            proxies=_proxy_arg(submit_proxy_address),
            stop_signal=stop_signal,
            proxy_expire_ts=proxy_expire_ts,
        )
        response.raise_for_status()
        await update_http_submit_step(ctx, thread_name, "校验结果")
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("腾讯问卷提交返回了非 JSON 对象")
        if classify_qq_submit_payload(payload) != QqSubmitResult.SUCCESS:
            _raise_qq_submit_failed(payload)
        await _confirm_qq_submit_persisted(
            survey_id,
            hash_value,
            headers=headers,
            proxies={},
            answer_session_id=answer_session_id,
            initial_session_data=session_data,
            submit_payload=payload,
        )
        mark_submit_proxy_success(ctx, submit_proxy_address)
        return True
    finally:
        ctx.clear_ai_prefill_answers(thread_name)


__all__ = ["QqSubmitResult", "brush_qq_http", "classify_qq_submit_payload"]
