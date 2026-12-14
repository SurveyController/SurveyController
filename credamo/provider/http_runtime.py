from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Mapping
from dataclasses import replace
from types import TracebackType
from typing import NotRequired, TypedDict, Unpack

import httpx
from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.core.persona.context import record_answer
from surveycore.core.psychometrics.joint_optimizer import CombinedPsychometricPlan
from surveycore.core.psychometrics.psychometric import DimensionPsychometricPlan
from surveycore.core.questions.distribution import record_pending_distribution_choice
from surveycore.credamo.provider.answering_builders import build_answer_action
from surveycore.credamo.provider.http_runtime import (
    _RESOLUTION,
    CredamoSubmitResult,
    _answer_page_url,
    _as_mapping_list,
    _build_signature_headers,
    _build_submit_body,
    _config_entry_for_question,
    _CredamoAnswerInit,
    _ensure_api_ok,
    _forced_index_from_config,
    _iter_raw_questions,
    _new_time_code,
    _noauth_short_url,
    _origin_from_url,
    _question_items,
    _raw_questions_for_submission,
    _resolve_httpx_proxy,
    _sample_answer_start_time_ms,
    _sample_duration_seconds,
    _short_url_from_url,
    classify_credamo_api_payload,
)
from surveycore.credamo.provider.http_runtime import (
    _numbered_raw_questions as _numbered_raw_questions,
)
from surveycore.credamo.provider.http_runtime import (
    _raw_question_type as _raw_question_type,
)
from surveycore.credamo.provider.parser import _CREDAMO_SURVEY_STATUS_PAUSED
from surveycore.providers.answering import AnswerAction
from surveycore.providers.answering.recording import record_answer_action
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.errors import SurveyPausedError, SurveyProviderUnavailableAtRuntimeError
from surveycore.providers.http_logic import build_http_logic_plan
from surveycore.providers.http_progress import update_http_submit_step

from software.core.config.codec import UserAgentProfile
from software.core.config.user_agents import DEFAULT_USER_AGENT
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http import async_client as async_http_client
from software.network.http.client_policy import ClientKey
from software.network.http.defaults import DEFAULT_HTTP_HEADERS
from software.network.http.submission import post_submission
from software.network.session_policy import mark_submit_proxy_success
from software.providers.contracts import ProviderSubmissionRejectedError, SubmitProxyLeaseFactory
from software.providers.http_runtime_base import (
    is_stopped,
    resolve_submit_proxy,
    validate_supported_questions,
)

_CREDAMO_REQUEST_TIMEOUT_SECONDS = 30


class _GetOptions(TypedDict):
    headers: dict[str, str]
    timeout: float
    params: NotRequired[dict[str, str]]


class _PostOptions(TypedDict):
    headers: dict[str, str]
    timeout: httpx.Timeout
    content: bytes
    extensions: dict[str, object]


class _CredamoHttpSession:
    def __init__(self, proxy_address: str | None = None) -> None:
        self.proxy_address = str(proxy_address or "").strip()
        self._client: httpx.AsyncClient | None = None
        self._manager: async_http_client._AsyncClientManager | None = None
        self._storage_key: tuple[int, ClientKey] | None = None

    async def __aenter__(self) -> _CredamoHttpSession:
        manager = async_http_client._current_client_manager()
        storage_key, entry, clients_to_close = manager.acquire(
            loop=asyncio.get_running_loop(),
            proxy=_resolve_httpx_proxy(self.proxy_address),
            verify=True,
            follow_redirects=True,
            trust_env=not bool(self.proxy_address),
        )
        if clients_to_close:
            await manager._close_clients(clients_to_close)
        self._manager, self._storage_key, self._client = manager, storage_key, entry.client
        return self

    async def __aexit__(
        self, *_exc: type[BaseException] | BaseException | TracebackType | None
    ) -> None:
        manager, storage_key = self._manager, self._storage_key
        self._client = self._manager = self._storage_key = None
        if manager is not None and storage_key is not None:
            await manager.release(storage_key)

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("见数 HTTP 会话尚未启动")
        return self._client

    async def get(self, url: str, **kwargs: Unpack[_GetOptions]) -> httpx.Response:
        return await self._ensure_client().get(url, **kwargs)

    async def post(self, url: str, **kwargs: Unpack[_PostOptions]) -> httpx.Response:
        return await self._ensure_client().post(url, **kwargs)


def _request_headers(
    *,
    origin: str,
    short_url: str,
    user_agent: str | None = None,
    answer_token: str = "",
    json_body: bool = False,
) -> dict[str, str]:
    headers = {
        **DEFAULT_HTTP_HEADERS,
        "User-Agent": str(user_agent or "").strip() or DEFAULT_USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Referer": _answer_page_url(origin, short_url),
        **_build_signature_headers(answer_token=answer_token),
    }
    if json_body:
        headers.update(Origin=origin.rstrip("/"), **{"Content-Type": "application/json"})
    return headers


def _json_payload(response: httpx.Response, label: str) -> Mapping[str, object]:
    try:
        payload = response.json()
    except ValueError as exc:
        response.raise_for_status()
        raise RuntimeError(f"见数{label}接口返回了非 JSON 内容") from exc
    if getattr(response, "is_error", False):
        message = ""
        if isinstance(payload, Mapping):
            message = str(
                payload.get("message") or payload.get("msg") or payload.get("code") or ""
            ).strip()
            if (
                label == "提交"
                and classify_credamo_api_payload(payload) == CredamoSubmitResult.FAILED
            ):
                raise ProviderSubmissionRejectedError(f"见数{label}失败：{message or payload}")
        if message:
            raise RuntimeError(f"见数{label}失败：{message}")
        response.raise_for_status()
    if not isinstance(payload, Mapping):
        raise RuntimeError(f"见数{label}接口返回了非 JSON 对象")
    return payload


async def _fetch_detail(
    session: _CredamoHttpSession, *, origin: str, short_url: str, headers: dict[str, str]
) -> Mapping[str, object]:
    response = await session.get(
        f"{origin.rstrip('/')}/v1/survey/noauth/detail/get/{short_url}",
        headers=headers,
        timeout=_CREDAMO_REQUEST_TIMEOUT_SECONDS,
    )
    detail = _ensure_api_ok(_json_payload(response, "详情"), "详情")
    status = detail.get("surveyStatus")
    if type(status) is int and status == _CREDAMO_SURVEY_STATUS_PAUSED:
        raise SurveyPausedError("见数问卷已暂停")
    return detail


async def _init_answer(
    session: _CredamoHttpSession,
    *,
    origin: str,
    short_url: str,
    time_code: str,
    headers: dict[str, str],
) -> _CredamoAnswerInit:
    response = await session.get(
        f"{origin.rstrip('/')}/v1/survey/answer/noauth/init/{short_url}",
        params={"timeCode": time_code, "accountCode": "CDM", "resolution": _RESOLUTION},
        headers=headers,
        timeout=_CREDAMO_REQUEST_TIMEOUT_SECONDS,
    )
    data = _ensure_api_ok(_json_payload(response, "初始化"), "初始化")
    answer_token = str(data.get("answerToken") or "").strip()
    if not answer_token:
        raise RuntimeError("见数初始化接口未返回 answerToken")
    try:
        timestamp_ms = int(data.get("timestamp") or int(time.time() * 1000))
    except Exception:
        timestamp_ms = int(time.time() * 1000)
    return _CredamoAnswerInit(
        answer_token=answer_token, timestamp_ms=timestamp_ms, time_code=time_code
    )


async def _build_actions(
    config: ExecutionConfig,
    ctx: ExecutionState,
    *,
    raw_by_num: Mapping[int, Mapping[str, object]],
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None,
    stop_signal: StopSignalLike | None,
    thread_name: str = "",
) -> list[AnswerAction]:
    questions = _question_items(config, raw_by_num)
    if not validate_supported_questions(questions, "见数", stop_signal):
        return []

    async def _build_action(question: SurveyQuestionMeta) -> AnswerAction | None:
        if is_stopped(stop_signal):
            return None
        entry = _config_entry_for_question(config, question)
        if entry is None:
            return None
        entry_type, config_index = entry
        if entry_type in {"single", "dropdown", "scale", "score"}:
            choices = _as_mapping_list(raw_by_num[question.num].get("choices"))
            question = replace(
                question,
                forced_option_index=_forced_index_from_config(config, question.num, choices),
            )
        q_num = int(getattr(question, "num", 0) or 0)
        action = build_answer_action(
            root_index=q_num - 1,
            question_num=q_num,
            entry_type=str(entry_type or ""),
            config_index=int(config_index or 0),
            config=config,
            question_meta=question,
            psycho_plan=psycho_plan,
        )
        if action is not None:
            _record_action(ctx, action, thread_name)
        return action

    return list((await build_http_logic_plan(questions, build_action=_build_action)).actions)


def _record_action(ctx: ExecutionState, action: AnswerAction, thread_name: str = "") -> None:
    record_answer_action(
        ctx,
        action,
        record_answer_fn=record_answer,
        record_pending_distribution_choice_fn=record_pending_distribution_choice,
        default_fill_text="",
        thread_name=thread_name,
    )


async def _save_answers(
    session: _CredamoHttpSession,
    *,
    origin: str,
    short_url: str,
    init_data: _CredamoAnswerInit,
    body: dict[str, object],
    user_agent: str | None,
    stop_signal: StopSignalLike | None = None,
    proxy_expire_ts: float | None = None,
) -> Mapping[str, object]:
    answer_token = init_data.answer_token
    response = await post_submission(
        session.post,
        f"{origin.rstrip('/')}/v1/survey/answer/noauth/save?timeCode={init_data.time_code}&answerToken={answer_token}",
        content=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        stop_signal=stop_signal,
        proxy_expire_ts=proxy_expire_ts,
        headers=_request_headers(
            origin=origin,
            short_url=short_url,
            user_agent=user_agent,
            answer_token=answer_token,
            json_body=True,
        ),
    )
    payload = _json_payload(response, "提交")
    try:
        return _ensure_api_ok(payload, "提交")
    except RuntimeError as exc:
        if classify_credamo_api_payload(payload) != CredamoSubmitResult.FAILED:
            raise
        raise ProviderSubmissionRejectedError(str(exc)) from exc


async def brush_credamo_http(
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
    origin = _origin_from_url(config.url)
    short_url = _noauth_short_url(_short_url_from_url(config.url))
    user_agent_value = str(user_agent or "").strip() or DEFAULT_USER_AGENT
    base_headers = _request_headers(origin=origin, short_url=short_url, user_agent=user_agent_value)
    async with _CredamoHttpSession() as read_session:
        try:
            detail_data = await _fetch_detail(
                read_session, origin=origin, short_url=short_url, headers=base_headers
            )
        except SurveyPausedError as exc:
            raise SurveyProviderUnavailableAtRuntimeError(str(exc)) from exc
        raw_questions = _iter_raw_questions(detail_data)
        if not raw_questions:
            raise RuntimeError("见数详情接口未返回可提交题目")
        raw_by_num = _raw_questions_for_submission(config, raw_questions)
        await update_http_submit_step(ctx, thread_name, "生成答案")
        actions = await _build_actions(
            config,
            ctx,
            raw_by_num=raw_by_num,
            psycho_plan=psycho_plan,
            stop_signal=stop_signal,
            thread_name=thread_name,
        )
        if not actions:
            return False
        duration_seconds = _sample_duration_seconds(config)
        if not bool(getattr(config, "submit_enabled", True)):
            logging.info("见数 HTTP 单测已生成答案，未提交。")
            return True

    if is_stopped(stop_signal):
        return False
    await update_http_submit_step(ctx, thread_name, "提交问卷")
    submit_headers = _request_headers(
        origin=origin, short_url=short_url, user_agent=user_agent_value
    )
    async with _CredamoHttpSession() as init_session:
        init_data = await _init_answer(
            init_session,
            origin=origin,
            short_url=short_url,
            time_code=_new_time_code(),
            headers=submit_headers,
        )
    if is_stopped(stop_signal):
        return False
    body = _build_submit_body(
        short_url=short_url,
        raw_by_num=raw_by_num,
        actions=actions,
        config=config,
        answer_started_at_ms=_sample_answer_start_time_ms(
            config, init_started_at_ms=init_data.timestamp_ms, duration_seconds=duration_seconds
        ),
        duration_seconds=duration_seconds,
    )
    proceed, submit_proxy_address, proxy_expire_ts = await resolve_submit_proxy(
        config, proxy_address, submit_proxy_lease_factory, stop_signal
    )
    if not proceed:
        return False
    async with _CredamoHttpSession(submit_proxy_address) as submit_session:
        await _save_answers(
            submit_session,
            origin=origin,
            short_url=short_url,
            init_data=init_data,
            body=body,
            user_agent=user_agent_value,
            stop_signal=stop_signal,
            proxy_expire_ts=proxy_expire_ts,
        )
    mark_submit_proxy_success(ctx, submit_proxy_address)
    await update_http_submit_step(ctx, thread_name, "校验结果")
    return True


__all__ = ["CredamoSubmitResult", "brush_credamo_http", "classify_credamo_api_payload"]
