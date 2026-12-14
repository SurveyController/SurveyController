from __future__ import annotations

import logging
import random
import ssl
import time
import uuid
from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.core.psychometrics.joint_optimizer import CombinedPsychometricPlan
from surveycore.core.psychometrics.psychometric import DimensionPsychometricPlan
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.errors import (
    SurveyProviderStatusError,
    SurveyProviderUnavailableAtRuntimeError,
)
from surveycore.providers.http_logic import (
    HttpLogicPlan,
    _ordered_questions,
    build_http_logic_plan,
    get_http_logic_fallback_reason,
)
from surveycore.providers.http_progress import update_http_submit_step
from surveycore.wjx.provider.http_runtime import (
    WjxSubmitResult,
    _build_jqsign,
    _extract_empty_gapfill_question_numbers,
    _extract_wjx_scene_id,
    _format_wjx_starttime,
    _proxy_arg,
    _question_items,
    _resolve_wjx_channel_profile,
    _resolve_wjx_submit_timing,
    _sample_ktimes,
    _shortid_from_url,
    _submit_domain,
    _submitdata_from_actions,
    classify_wjx_submit_response,
)
from surveycore.wjx.provider.http_runtime import (
    _raise_submit_rejected as _raise_submit_rejected_legacy,
)

import software.network.http as http_client
from software.core.ai.batch_runtime import (
    assert_no_ai_placeholders_in_actions,
    prefill_ai_answers_for_questions,
    prefill_and_record_changes,
    record_ai_aware_answer_action,
)
from software.core.config.codec import UserAgentProfile
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http.client_policy import Proxies, RequestOptions
from software.network.http.defaults import DEFAULT_HTTP_HEADERS
from software.network.http.submission import SubmissionConnectionError, post_submission
from software.network.proxy.pool import mask_proxy_for_log
from software.network.session_policy import mark_submit_proxy_success
from software.providers.contracts import SubmitProxyLeaseFactory
from software.providers.http_runtime_base import (
    is_stopped,
    raise_submission_rejected,
    resolve_submit_proxy,
    validate_supported_questions,
)
from software.providers.http_runtime_base import (
    resolve_user_agent as _resolve_user_agent,
)
from wjx.provider.answering_builders import build_answer_action
from wjx.provider.parser import _raise_wjx_page_state_errors

_DEFAULT_WJX_SCENE_ID = _extract_wjx_scene_id("")
_DEFAULT_RAISE_PAGE_STATE_ERRORS = _raise_wjx_page_state_errors
_DEFAULT_EXTRACT_EMPTY_GAPFILL = _extract_empty_gapfill_question_numbers
_DEFAULT_EXTRACT_SCENE_ID = _extract_wjx_scene_id
_DEFAULT_PREFILL_AI_ANSWERS = prefill_ai_answers_for_questions
_WJX_PAGE_LOAD_TIMEOUT_SECONDS = 20


@lru_cache(maxsize=64)
def _resolve_wjx_url_parts(url: str) -> tuple[str, str, str]:
    shortid, domain = _shortid_from_url(url), _submit_domain(url)
    return shortid, domain, f"https://{domain}/joinnew/processjq.ashx"


def _get_cached_wjx_questions(config: ExecutionConfig) -> tuple[list[SurveyQuestionMeta], str]:
    metadata = config.questions_metadata or {}
    cache_key = (id(metadata), len(metadata))
    cached = getattr(config, "_wjx_questions_cache", None)
    if cached is not None and cached[0] == cache_key:
        return cached[1], cached[3]
    ordered = _ordered_questions(_question_items(config))
    fallback_reason = str(get_http_logic_fallback_reason(ordered) or "")
    config._wjx_questions_cache = cache_key, ordered, False, fallback_reason, 0
    return ordered, fallback_reason


def _config_may_need_ai_prefill(config: ExecutionConfig) -> bool:
    return any(config.text_ai_flags or ()) or any(
        bool(table) and any(table)
        for table in (
            config.single_option_fill_texts,
            config.droplist_option_fill_texts,
            config.multiple_option_fill_texts,
        )
    )


@lru_cache(maxsize=16)
def _validate_wjx_page_state_cached(html: str) -> None:
    _DEFAULT_RAISE_PAGE_STATE_ERRORS(html)


@lru_cache(maxsize=16)
def _extract_empty_gapfill_cached(html: str) -> tuple[int, ...]:
    return () if "gapfill" not in html.lower() else _DEFAULT_EXTRACT_EMPTY_GAPFILL(html)


@lru_cache(maxsize=16)
def _extract_scene_id_cached(html: str) -> str:
    return (
        _DEFAULT_WJX_SCENE_ID
        if (not html or "scene" not in html.lower())
        else _DEFAULT_EXTRACT_SCENE_ID(html)
    )


def _raise_submit_rejected(
    config: ExecutionConfig, response_text: str, *, proxy_address: str | None = None
) -> None:
    raise_submission_rejected(
        _raise_submit_rejected_legacy, config, response_text, proxy_address=proxy_address
    )


def _http_url(url: str) -> str | None:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    return urlunsplit(("http", parsed.netloc, parsed.path, parsed.query, ""))


def _has_tls_certificate_error(exc: BaseException) -> bool:
    pending: BaseException | None = exc
    seen: set[int] = set()
    while pending is not None and id(pending) not in seen:
        seen.add(id(pending))
        if isinstance(pending, ssl.SSLCertVerificationError):
            return True
        pending = pending.__cause__ or pending.__context__
    return False


async def _load_wjx_page(url: str, *, headers: dict[str, str], proxies: Proxies) -> str:
    response = await http_client.aget(
        url, timeout=_WJX_PAGE_LOAD_TIMEOUT_SECONDS, headers=headers, proxies=proxies
    )
    response.raise_for_status()
    page_html = str(response.text or "")
    try:
        if _raise_wjx_page_state_errors is _DEFAULT_RAISE_PAGE_STATE_ERRORS:
            _validate_wjx_page_state_cached(page_html)
        else:
            _raise_wjx_page_state_errors(page_html)
    except SurveyProviderStatusError as exc:
        raise SurveyProviderUnavailableAtRuntimeError(str(exc)) from exc
    return page_html


async def _build_action_plan(
    config: ExecutionConfig,
    ctx: ExecutionState,
    *,
    psycho_plan: DimensionPsychometricPlan | CombinedPsychometricPlan | None,
    stop_signal: StopSignalLike | None,
    thread_name: str = "",
) -> HttpLogicPlan:
    questions, fallback_reason = _get_cached_wjx_questions(config)
    if not validate_supported_questions(questions, "问卷星", stop_signal):
        return HttpLogicPlan(actions=())
    if fallback_reason:
        raise RuntimeError(f"{fallback_reason}，暂不支持纯 HTTP 提交")

    stopped = False

    async def _build_action(question: SurveyQuestionMeta) -> AnswerAction | None:
        nonlocal stopped
        if is_stopped(stop_signal):
            stopped = True
            return None
        action = await build_answer_action(
            None,
            question,
            ctx,
            psycho_plan=psycho_plan,
            thread_name=thread_name,
            allow_ai_placeholder=True,
        )
        if action is None:
            raise RuntimeError(f"第{int(question.num or 0)}题暂不支持纯 HTTP 提交")
        record_ai_aware_answer_action(ctx, action, thread_name)
        return action

    plan = await build_http_logic_plan(questions, build_action=_build_action)
    if stopped:
        return HttpLogicPlan(actions=())
    actions = list(plan.actions)
    if (
        prefill_ai_answers_for_questions is not _DEFAULT_PREFILL_AI_ANSWERS
        or _config_may_need_ai_prefill(config)
    ):
        await prefill_and_record_changes(
            questions, actions, ctx, thread_name, prefill_ai_answers_for_questions
        )
    return HttpLogicPlan(
        actions=tuple(actions),
        skipped_question_nums=plan.skipped_question_nums,
        terminated_early=plan.terminated_early,
    )


async def brush_wjx_http(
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
    if is_stopped(stop_signal):
        return False
    try:
        shortid, domain, submit_url = _resolve_wjx_url_parts(config.url)
        user_agent_value = _resolve_user_agent(user_agent)
        headers = {**DEFAULT_HTTP_HEADERS, "User-Agent": user_agent_value, "Referer": config.url}
        page_html = await _load_wjx_page(config.url, headers=headers, proxies={})

        await update_http_submit_step(ctx, thread_name, "生成答案")
        plan = await _build_action_plan(
            config, ctx, psycho_plan=psycho_plan, stop_signal=stop_signal, thread_name=thread_name
        )
        actions = list(plan.actions)
        if not actions:
            return False
        assert_no_ai_placeholders_in_actions(actions, provider_label="问卷星")
        empty_gapfill = (
            _extract_empty_gapfill_cached(page_html)
            if _extract_empty_gapfill_question_numbers is _DEFAULT_EXTRACT_EMPTY_GAPFILL
            else _extract_empty_gapfill_question_numbers(page_html)
        )
        questions_list, _ = _get_cached_wjx_questions(config)
        submitdata = _submitdata_from_actions(
            actions,
            questions=questions_list,
            skipped_question_nums=plan.skipped_question_nums,
            empty_question_nums=empty_gapfill,
        )
        if not bool(getattr(config, "submit_enabled", True)):
            logging.info("问卷星 HTTP 单测已生成答案，未提交。")
            return True

        current_ms = int(time.time() * 1000)
        start_seconds, ktimes = _resolve_wjx_submit_timing(
            page_html=page_html, current_ms=current_ms, sampled_ktimes=_sample_ktimes(config)
        )
        scene_id = (
            _extract_scene_id_cached(page_html)
            if _extract_wjx_scene_id is _DEFAULT_EXTRACT_SCENE_ID
            else _extract_wjx_scene_id(page_html)
        )
        jqnonce = str(uuid.uuid4())
        channel = _resolve_wjx_channel_profile(user_agent_value, user_agent_profile)
        params = {
            "shortid": shortid,
            "starttime": _format_wjx_starttime(start_seconds),
            "cst": str(start_seconds * 1000),
            "source": channel.source,
            "submittype": "1",
            "ktimes": str(ktimes),
            "rn": str(2000000000 + random.random() * 100000000),
            "jcn": shortid,
            "nw": "1",
            "jwt": "4",
            "jpm": "62",
            "capt": "2",
            "t": str(current_ms),
            "jqnonce": jqnonce,
            "jqsign": _build_jqsign(jqnonce, ktimes),
            **channel.extra_params,
        }
        await update_http_submit_step(ctx, thread_name, "提交问卷")
        proceed, submit_proxy, proxy_expire_ts = await resolve_submit_proxy(
            config, proxy_address, submit_proxy_lease_factory, stop_signal
        )
        if not proceed:
            return False
        if submit_proxy:
            logging.debug("问卷星 HTTP 提交使用随机IP：%s", mask_proxy_for_log(submit_proxy))
        submit_headers = {
            **headers,
            "Accept": "text/plain, */*; q=0.01",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": f"https://{domain}",
            "X-Requested-With": "XMLHttpRequest",
        }
        req_kwargs: RequestOptions = {
            "headers": submit_headers,
            "params": params,
            "data": {"submitdata": submitdata, "sceneId": scene_id},
            "proxies": _proxy_arg(submit_proxy),
            "allow_redirects": False,
        }
        try:
            response = await post_submission(
                http_client.apost,
                submit_url,
                stop_signal=stop_signal,
                proxy_expire_ts=proxy_expire_ts,
                **req_kwargs,
            )
        except SubmissionConnectionError as exc:
            if (
                exc.pool_timeout
                or _has_tls_certificate_error(exc)
                or (proxy_expire_ts is not None and proxy_expire_ts <= time.time())
            ):
                raise
            if is_stopped(stop_signal):
                return False
            logging.info("问卷星 HTTPS 提交连接失败，尝试 HTTP 提交")
            req_kwargs["headers"] = {
                **submit_headers,
                "Origin": f"http://{domain}",
                "Referer": _http_url(config.url) or config.url,
            }
            response = await post_submission(
                http_client.apost,
                f"http://{domain}/joinnew/processjq.ashx",
                stop_signal=stop_signal,
                proxy_expire_ts=proxy_expire_ts,
                **req_kwargs,
            )
        try:
            response.raise_for_status()
        except http_client.HTTPError as exc:
            if exc.response.is_redirect:
                raise SurveyProviderUnavailableAtRuntimeError(
                    "问卷星提交请求收到重定向，已停止本轮"
                ) from exc
            raise
        await update_http_submit_step(ctx, thread_name, "校验结果")
        response_text = str(response.text or "").strip()
        if classify_wjx_submit_response(response_text) != WjxSubmitResult.SUCCESS:
            _raise_submit_rejected(config, response_text, proxy_address=submit_proxy)
        mark_submit_proxy_success(ctx, submit_proxy)
        return True
    finally:
        ctx.clear_ai_prefill_answers(thread_name)


__all__ = ["WjxSubmitResult", "brush_wjx_http", "classify_wjx_submit_response"]
