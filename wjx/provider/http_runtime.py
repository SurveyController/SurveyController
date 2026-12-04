from __future__ import annotations

import logging
import random
import ssl
import time
import uuid
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyEnterpriseUnavailableError,
    SurveyNotOpenError,
    SurveyPausedError,
    SurveyProviderUnavailableAtRuntimeError,
    SurveyStoppedError,
)
from surveycore.providers.http_logic import (
    HttpLogicPlan,
    _ordered_questions,
    _question_is_visible,
    _resolve_jump_target,
    build_http_logic_plan,
    get_http_logic_fallback_reason,
)
from surveycore.providers.http_progress import update_http_submit_step
from surveycore.wjx.provider.http_runtime import (
    WjxSubmitResult as WjxSubmitResult,
)
from surveycore.wjx.provider.http_runtime import (
    _build_jqsign as _build_jqsign,
)
from surveycore.wjx.provider.http_runtime import (
    _extract_empty_gapfill_question_numbers as _extract_empty_gapfill_question_numbers,
)
from surveycore.wjx.provider.http_runtime import (
    _extract_wjx_scene_id as _extract_wjx_scene_id,
)
from surveycore.wjx.provider.http_runtime import (
    _format_wjx_starttime as _format_wjx_starttime,
)
from surveycore.wjx.provider.http_runtime import (
    _proxy_arg as _proxy_arg,
)
from surveycore.wjx.provider.http_runtime import (
    _question_items as _question_items,
)
from surveycore.wjx.provider.http_runtime import (
    _raise_submit_rejected as _raise_submit_rejected_legacy,
)
from surveycore.wjx.provider.http_runtime import (
    _resolve_wjx_channel_profile as _resolve_wjx_channel_profile,
)
from surveycore.wjx.provider.http_runtime import (
    _resolve_wjx_submit_timing as _resolve_wjx_submit_timing,
)
from surveycore.wjx.provider.http_runtime import (
    _sample_ktimes as _sample_ktimes,
)
from surveycore.wjx.provider.http_runtime import (
    _shortid_from_url as _shortid_from_url,
)
from surveycore.wjx.provider.http_runtime import (
    _submit_domain as _submit_domain,
)
from surveycore.wjx.provider.http_runtime import (
    _submitdata_from_actions as _submitdata_from_actions,
)
from surveycore.wjx.provider.http_runtime import (
    classify_wjx_submit_response as classify_wjx_submit_response,
)

import software.network.http as http_client
from software.core.ai.batch_runtime import (
    assert_no_ai_placeholders_in_actions,
    prefill_ai_answers_for_questions,
    record_ai_aware_answer_action,
)
from software.core.config.codec import UserAgentProfile
from software.core.config.user_agents import DEFAULT_USER_AGENT, USER_AGENT_PRESETS
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http.defaults import DEFAULT_HTTP_HEADERS
from software.network.http.submission import SubmissionConnectionError, post_submission
from software.network.proxy.pool import mask_proxy_for_log
from software.network.session_policy import SubmitProxyUnavailableError, mark_submit_proxy_success
from software.providers.contracts import ProviderSubmissionRejectedError
from wjx.provider.answering_builders import build_answer_action
from wjx.provider.parser import _raise_wjx_page_state_errors

_DEFAULT_WJX_SCENE_ID = _extract_wjx_scene_id("")
_DEFAULT_RAISE_PAGE_STATE_ERRORS = _raise_wjx_page_state_errors
_DEFAULT_EXTRACT_EMPTY_GAPFILL = _extract_empty_gapfill_question_numbers
_DEFAULT_EXTRACT_SCENE_ID = _extract_wjx_scene_id
_DEFAULT_PREFILL_AI_ANSWERS = prefill_ai_answers_for_questions
_DEFAULT_BUILD_HTTP_LOGIC_PLAN = build_http_logic_plan


@lru_cache(maxsize=64)
def _resolve_wjx_url_parts(url: str) -> tuple[str, str, str]:
    shortid = _shortid_from_url(url)
    domain = _submit_domain(url)
    return shortid, domain, f"https://{domain}/joinnew/processjq.ashx"


def _get_cached_wjx_questions(
    config: ExecutionConfig,
) -> tuple[list[SurveyQuestionMeta], bool, str, int]:
    metadata = config.questions_metadata or {}
    cache_key = (id(metadata), len(metadata))
    cached = getattr(config, "_wjx_questions_cache", None)
    if cached is not None and cached[0] == cache_key:
        return cached[1], cached[2], cached[3], cached[4]
    ordered = _ordered_questions(_question_items(config))
    has_logic = any(
        bool(q.has_jump)
        or bool(q.jump_rules)
        or bool(q.has_display_condition)
        or bool(q.display_conditions)
        for q in ordered
    )
    fallback_reason = str(get_http_logic_fallback_reason(ordered) or "")
    max_qnum = max((int(getattr(item, "num", 0) or 0) for item in ordered), default=0)
    setattr(
        config,
        "_wjx_questions_cache",
        (cache_key, ordered, has_logic, fallback_reason, max_qnum),
    )
    return ordered, has_logic, fallback_reason, max_qnum


def _config_may_need_ai_prefill(config: ExecutionConfig) -> bool:
    if any(config.text_ai_flags or ()):
        return True
    for table in (
        config.single_option_fill_texts,
        config.droplist_option_fill_texts,
        config.multiple_option_fill_texts,
    ):
        if table and any(table):
            return True
    return False


@lru_cache(maxsize=16)
def _validate_wjx_page_state_cached(html: str) -> None:
    _DEFAULT_RAISE_PAGE_STATE_ERRORS(html)


@lru_cache(maxsize=16)
def _extract_empty_gapfill_cached(html: str) -> tuple[int, ...]:
    if "gapfill" not in html and "gapfill" not in html.lower():
        return ()
    return _DEFAULT_EXTRACT_EMPTY_GAPFILL(html)


@lru_cache(maxsize=16)
def _extract_scene_id_cached(html: str) -> str:
    if not html:
        return _DEFAULT_WJX_SCENE_ID
    if "scene" not in html and "scene" not in html.lower():
        return _DEFAULT_WJX_SCENE_ID
    return _DEFAULT_EXTRACT_SCENE_ID(html)


def _raise_submit_rejected(
    config: ExecutionConfig,
    response_text: str,
    *,
    proxy_address: str | None = None,
) -> None:
    try:
        _raise_submit_rejected_legacy(config, response_text, proxy_address=proxy_address)
    except SubmissionVerificationRequiredError:
        raise
    except RuntimeError as exc:
        raise ProviderSubmissionRejectedError(str(exc)) from exc


_WJX_PAGE_LOAD_TIMEOUT_SECONDS = 20


def _resolve_user_agent(user_agent: str | None) -> str:
    text = str(user_agent or "").strip()
    if text:
        return text
    return str(DEFAULT_USER_AGENT or USER_AGENT_PRESETS.get("pc_web", {}).get("ua") or "").strip()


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


async def _load_wjx_page(url: str, *, headers: dict[str, str], proxies: Any) -> str:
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
    except (
        SurveyPausedError,
        SurveyStoppedError,
        SurveyEnterpriseUnavailableError,
        SurveyNotOpenError,
    ) as exc:
        raise SurveyProviderUnavailableAtRuntimeError(str(exc)) from exc
    return page_html


async def _build_action_plan(
    config: ExecutionConfig,
    ctx: ExecutionState,
    *,
    psycho_plan: Any,
    stop_signal: Any,
    thread_name: str = "",
) -> HttpLogicPlan:
    questions, has_logic, fallback_reason, max_question_num = _get_cached_wjx_questions(config)
    for question in questions:
        if stop_signal is not None and stop_signal.is_set():
            return HttpLogicPlan(actions=())
        if bool(getattr(question, "unsupported", False)):
            raise RuntimeError(
                f"问卷星第{question.num}题暂不支持：{question.unsupported_reason or question.type_code}"
            )

    if build_http_logic_plan is _DEFAULT_BUILD_HTTP_LOGIC_PLAN:
        if fallback_reason:
            raise RuntimeError(f"{fallback_reason}，暂不支持纯 HTTP 提交")
        fast_actions: list[AnswerAction] = []
        skipped_question_nums: list[int] = []
        if not has_logic:
            for question in questions:
                if stop_signal is not None and stop_signal.is_set():
                    return HttpLogicPlan(actions=())
                q_num = int(question.num or 0)
                if q_num <= 0:
                    continue
                action = await build_answer_action(
                    None,
                    question,
                    ctx,
                    psycho_plan=psycho_plan,
                    thread_name=thread_name,
                    allow_ai_placeholder=True,
                )
                if action is None:
                    raise RuntimeError(f"第{q_num}题暂不支持纯 HTTP 提交")
                record_ai_aware_answer_action(ctx, action, thread_name)
                fast_actions.append(action)
            plan = HttpLogicPlan(actions=tuple(fast_actions))
        else:
            action_by_question_num: dict[int, AnswerAction] = {}
            jump_target_num: int | None = None
            terminated_early = False
            for question_index, question in enumerate(questions):
                if stop_signal is not None and stop_signal.is_set():
                    return HttpLogicPlan(actions=())
                q_num = int(question.num or 0)
                if q_num <= 0:
                    continue
                if jump_target_num is not None:
                    if q_num < jump_target_num:
                        skipped_question_nums.append(q_num)
                        continue
                    jump_target_num = None
                if question.has_display_condition or question.display_conditions:
                    if not _question_is_visible(question, action_by_question_num):
                        skipped_question_nums.append(q_num)
                        continue
                action = await build_answer_action(
                    None,
                    question,
                    ctx,
                    psycho_plan=psycho_plan,
                    thread_name=thread_name,
                    allow_ai_placeholder=True,
                )
                if action is None:
                    raise RuntimeError(f"第{q_num}题暂不支持纯 HTTP 提交")
                record_ai_aware_answer_action(ctx, action, thread_name)
                action_by_question_num[q_num] = action
                fast_actions.append(action)
                if question.has_jump or question.jump_rules:
                    jump_target, terminates_survey = _resolve_jump_target(question, action)
                    if jump_target is None:
                        continue
                    if terminates_survey or jump_target > max_question_num:
                        skipped_question_nums.extend(
                            item.num for item in questions[question_index + 1 :]
                        )
                        terminated_early = True
                        break
                    jump_target_num = jump_target
            plan = HttpLogicPlan(
                actions=tuple(fast_actions),
                skipped_question_nums=tuple(skipped_question_nums),
                terminated_early=terminated_early,
            )
    else:

        async def _build_action(question: SurveyQuestionMeta) -> AnswerAction | None:
            if stop_signal is not None and stop_signal.is_set():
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

        plan = await build_http_logic_plan(
            questions,
            build_action=_build_action,
        )
    if (
        prefill_ai_answers_for_questions is _DEFAULT_PREFILL_AI_ANSWERS
        and not _config_may_need_ai_prefill(config)
    ):
        return plan
    actions = list(plan.actions)
    original_actions = {int(action.question_num or 0): action for action in actions}
    await prefill_ai_answers_for_questions(
        questions,
        actions,
        ctx,
        thread_name=thread_name,
    )
    for action in actions:
        before = original_actions.get(int(action.question_num or 0))
        if before is not None and action != before:
            record_ai_aware_answer_action(ctx, action, thread_name)
    return HttpLogicPlan(
        actions=tuple(actions),
        skipped_question_nums=plan.skipped_question_nums,
        terminated_early=plan.terminated_early,
    )


async def brush_wjx_http(
    config: ExecutionConfig,
    ctx: ExecutionState,
    *,
    stop_signal: Any = None,
    thread_name: str = "",
    psycho_plan: Any = None,
    proxy_address: str | None = None,
    user_agent: str | None = None,
    user_agent_profile: UserAgentProfile | None = None,
    submit_proxy_lease_factory: Any = None,
) -> bool:
    if stop_signal is not None and stop_signal.is_set():
        return False
    try:
        shortid, domain, submit_url = _resolve_wjx_url_parts(config.url)
        user_agent_value = _resolve_user_agent(user_agent)
        headers = {
            **DEFAULT_HTTP_HEADERS,
            "User-Agent": user_agent_value,
            "Referer": config.url,
        }
        page_html = await _load_wjx_page(config.url, headers=headers, proxies={})

        await update_http_submit_step(ctx, thread_name, "生成答案")
        plan = await _build_action_plan(
            config,
            ctx,
            psycho_plan=psycho_plan,
            stop_signal=stop_signal,
            thread_name=thread_name,
        )
        actions = list(plan.actions)
        if not actions:
            return False
        assert_no_ai_placeholders_in_actions(actions, provider_label="问卷星")
        empty_gapfill_nums = (
            _extract_empty_gapfill_cached(page_html)
            if _extract_empty_gapfill_question_numbers is _DEFAULT_EXTRACT_EMPTY_GAPFILL
            else _extract_empty_gapfill_question_numbers(page_html)
        )
        questions_list, _, _, _ = _get_cached_wjx_questions(config)
        submitdata = _submitdata_from_actions(
            actions,
            questions=questions_list,
            skipped_question_nums=plan.skipped_question_nums,
            empty_question_nums=empty_gapfill_nums,
        )
        if not bool(getattr(config, "submit_enabled", True)):
            logging.info("问卷星 HTTP 单测已生成答案，未提交。")
            return True

        current_ms = int(time.time() * 1000)
        ktimes = _sample_ktimes(config)
        start_seconds, ktimes = _resolve_wjx_submit_timing(
            page_html=page_html,
            current_ms=current_ms,
            sampled_ktimes=ktimes,
        )
        scene_id = (
            _extract_scene_id_cached(page_html)
            if _extract_wjx_scene_id is _DEFAULT_EXTRACT_SCENE_ID
            else _extract_wjx_scene_id(page_html)
        )
        jqnonce = str(uuid.uuid4())
        channel_profile = _resolve_wjx_channel_profile(user_agent_value, user_agent_profile)
        params = {
            "shortid": shortid,
            "starttime": _format_wjx_starttime(start_seconds),
            "cst": str(start_seconds * 1000),
            "source": channel_profile.source,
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
        }
        params.update(channel_profile.extra_params)
        await update_http_submit_step(ctx, thread_name, "提交问卷")
        submit_proxy_address = str(proxy_address or "").strip() or None
        submit_proxy_lease = None
        if submit_proxy_lease_factory is not None:
            submit_proxy_lease = await submit_proxy_lease_factory()
            submit_proxy_address = (
                str(getattr(submit_proxy_lease, "address", "") or "").strip() or None
            )
        if stop_signal is not None and stop_signal.is_set():
            return False
        if bool(getattr(config, "random_proxy_ip_enabled", False)) and not submit_proxy_address:
            raise SubmitProxyUnavailableError("提交前未获取到随机 IP")
        proxy_expire_ts = (
            submit_proxy_lease.expire_ts
            if submit_proxy_address and submit_proxy_lease is not None
            else None
        )
        submit_proxies = _proxy_arg(submit_proxy_address)
        if str(submit_proxy_address or "").strip():
            logging.debug(
                "问卷星 HTTP 提交使用随机IP：%s", mask_proxy_for_log(submit_proxy_address)
            )
        submit_headers = {
            **headers,
            "Accept": "text/plain, */*; q=0.01",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": f"https://{domain}",
            "X-Requested-With": "XMLHttpRequest",
        }
        submit_data = {"submitdata": submitdata, "sceneId": scene_id}
        request_kwargs: dict[str, Any] = {
            "params": params,
            "data": submit_data,
            "proxies": submit_proxies,
            "allow_redirects": False,
            "stop_signal": stop_signal,
            "proxy_expire_ts": proxy_expire_ts,
        }
        try:
            response = await post_submission(
                http_client.apost, submit_url, headers=submit_headers, **request_kwargs
            )
        except SubmissionConnectionError as exc:
            if exc.pool_timeout or _has_tls_certificate_error(exc):
                raise
            if stop_signal is not None and stop_signal.is_set():
                return False
            if proxy_expire_ts is not None and proxy_expire_ts <= time.time():
                raise
            fallback_headers = {
                **submit_headers,
                "Origin": f"http://{domain}",
                "Referer": _http_url(config.url) or config.url,
            }
            logging.info("问卷星 HTTPS 提交连接失败，尝试 HTTP 提交")
            response = await post_submission(
                http_client.apost,
                f"http://{domain}/joinnew/processjq.ashx",
                headers=fallback_headers,
                **request_kwargs,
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
            _raise_submit_rejected(config, response_text, proxy_address=submit_proxy_address)
        mark_submit_proxy_success(ctx, submit_proxy_address)
        return True
    finally:
        ctx.clear_ai_prefill_answers(thread_name)


__all__ = [
    "WjxSubmitResult",
    "brush_wjx_http",
    "classify_wjx_submit_response",
]
