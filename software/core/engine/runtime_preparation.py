from __future__ import annotations

import copy
import logging
import threading
from collections import deque
from dataclasses import replace
from typing import Any, List, Optional, Tuple, cast

from surveycore.core.psychometrics.psychometric import normalize_target_alpha
from surveycore.core.questions.config import configure_probabilities, validate_question_config
from surveycore.core.reverse_fill import ReverseFillSpec
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.errors import SurveyProviderStatusError
from surveycore.wjx.provider.parser import (
    _extract_allow_weixin,
    _raise_wjx_page_state_errors,
)

from software.core.config.answer_datetime_window import (
    answer_datetime_window_to_epoch_ms,
    normalize_answer_datetime_window,
    parse_answer_datetime_string,
)
from software.core.config.codec import clone_questions_info
from software.core.config.schema import RuntimeConfig
from software.core.engine.constants import HTTP_MAX_THREADS
from software.core.engine.execution_artifacts import (
    PreparedExecutionArtifacts,
    RuntimePreparationError,
)
from software.core.reverse_fill.intent import resolve_reverse_fill_intent
from software.core.reverse_fill.validation import (
    build_enabled_reverse_fill_spec,
)
from software.core.task import ExecutionConfig
from software.network.http.defaults import DEFAULT_HTTP_HEADERS
from software.network.proxy import set_proxy_occupy_minute_by_answer_duration
from software.providers.common import (
    SURVEY_PROVIDER_WJX,
    detect_survey_provider,
    make_provider_question_key,
    normalize_survey_provider,
    supports_answer_datetime_window,
)


def _resolve_thread_limit(config: RuntimeConfig) -> int:
    del config
    return HTTP_MAX_THREADS


def _resolve_survey_provider(config: RuntimeConfig) -> str:
    return normalize_survey_provider(
        getattr(config, "survey_provider", None),
        default=detect_survey_provider(getattr(config, "url", "")) or SURVEY_PROVIDER_WJX,
    )


def _resolve_survey_title(config: RuntimeConfig, fallback_title: str) -> str:
    config_title = str(getattr(config, "survey_title", "") or "")
    return config_title or str(fallback_title or "")


def _resolve_proxy_answer_duration(config: RuntimeConfig) -> Tuple[int, int]:
    raw = getattr(config, "answer_duration", None) or (0, 0)
    return (int(raw[0]), int(raw[1]))


def _resolve_answer_datetime_window(config: RuntimeConfig) -> tuple[str, str]:
    return normalize_answer_datetime_window(getattr(config, "answer_datetime_window", ("", "")))


def _validate_answer_datetime_window(config: RuntimeConfig, survey_provider: str) -> None:
    if not supports_answer_datetime_window(survey_provider):
        return
    start_text, end_text = _resolve_answer_datetime_window(config)
    if not start_text and not end_text:
        return
    if not start_text or not end_text:
        raise RuntimePreparationError("见数作答时间窗未配完整，请先设置开始和结束日期时间")
    start_dt = parse_answer_datetime_string(start_text)
    end_dt = parse_answer_datetime_string(end_text)
    if start_dt is None or end_dt is None:
        raise RuntimePreparationError("见数作答时间窗格式无效，请重新选择日期时间")
    if end_dt <= start_dt:
        raise RuntimePreparationError("见数结束日期时间必须晚于开始日期时间")
    max_duration_seconds = max(0, int((getattr(config, "answer_duration", (0, 0))[1])))
    window_seconds = int((end_dt - start_dt).total_seconds())
    if window_seconds < max_duration_seconds:
        raise RuntimePreparationError("见数作答时间窗太窄，容不下当前最长作答时长")


def _check_wjx_survey_page(
    config: RuntimeConfig,
    survey_provider: str,
    stop_signal: threading.Event | None = None,
) -> bool | None:
    if survey_provider != SURVEY_PROVIDER_WJX:
        return None
    url = str(getattr(config, "url", "") or "").strip()
    if not url:
        return None
    if stop_signal is not None and stop_signal.is_set():
        return None
    try:
        import software.network.http as http_client

        response = http_client.get(url, timeout=8, headers=DEFAULT_HTTP_HEADERS, proxies={})
        response.raise_for_status()
    except Exception:
        logging.info("启动前问卷星状态复查失败，已放行到运行时处理", exc_info=True)
        return None
    if stop_signal is not None and stop_signal.is_set():
        return None
    _raise_wjx_page_state_errors(response.text)
    return _extract_allow_weixin(response.text)


def _build_questions_metadata(
    questions_info: List[SurveyQuestionMeta],
) -> dict[int, SurveyQuestionMeta]:
    metadata: dict[int, SurveyQuestionMeta] = {}
    for item in questions_info:
        try:
            question_num = int(item.num or 0)
        except Exception:
            question_num = 0
        if question_num > 0:
            metadata[question_num] = item
    return metadata


def _build_provider_question_metadata(
    questions_info: List[SurveyQuestionMeta],
) -> dict[str, SurveyQuestionMeta]:
    metadata: dict[str, SurveyQuestionMeta] = {}
    for item in questions_info:
        provider_key = make_provider_question_key(
            getattr(item, "provider", None),
            getattr(item, "provider_page_id", None),
            getattr(item, "provider_question_id", None),
        )
        if provider_key and provider_key not in metadata:
            metadata[provider_key] = item
    return metadata


def _build_execution_config_template(
    config: RuntimeConfig,
    *,
    survey_title: str,
    survey_provider: str,
    weixin_only: bool,
    reverse_fill_spec: Optional[ReverseFillSpec],
    questions_info: List[SurveyQuestionMeta],
) -> ExecutionConfig:
    try:
        psycho_target_alpha = normalize_target_alpha(getattr(config, "psycho_target_alpha", None))
    except Exception:
        psycho_target_alpha = normalize_target_alpha(None)

    thread_limit = _resolve_thread_limit(config)
    requested_target_num = max(1, int(getattr(config, "target", 1) or 1))
    requested_num_threads = max(1, int(getattr(config, "threads", 1) or 1))
    if reverse_fill_spec is not None:
        requested_target_num = max(1, int(getattr(reverse_fill_spec, "target_num", 0) or 1))
        requested_num_threads = max(
            1,
            int(
                getattr(
                    config,
                    "reverse_fill_threads",
                    getattr(config, "threads", 1),
                )
                or 1
            ),
        )
        requested_num_threads = min(requested_num_threads, requested_target_num)

    max_submit_attempts = max(0, int(getattr(config, "max_submit_attempts", 0) or 0))
    fail_threshold = min(5, max_submit_attempts) if max_submit_attempts > 0 else 5
    execution_config = ExecutionConfig(
        url=str(getattr(config, "url", "") or ""),
        survey_title=survey_title,
        survey_provider=survey_provider,
        target_num=requested_target_num,
        num_threads=max(1, min(thread_limit, requested_num_threads)),
        fail_threshold=fail_threshold,
        max_submit_attempts=max_submit_attempts,
        submit_interval_range_seconds=(
            int(getattr(config, "submit_interval", (0, 0))[0]),
            int(getattr(config, "submit_interval", (0, 0))[1]),
        ),
        answer_duration_range_seconds=(
            int(getattr(config, "answer_duration", (0, 0))[0]),
            int(getattr(config, "answer_duration", (0, 0))[1]),
        ),
        answer_datetime_window_ms=answer_datetime_window_to_epoch_ms(
            getattr(config, "answer_datetime_window", ("", ""))
        ),
        random_proxy_ip_enabled=bool(getattr(config, "random_ip_enabled", False)),
        proxy_source=str(getattr(config, "proxy_source", "default") or "default").strip().lower(),
        proxy_ip_pool=deque(),
        random_user_agent_enabled=(
            config.weixin_random_ua_enabled if weixin_only else config.random_ua_enabled
        ),
        user_agent_ratios=dict(
            config.weixin_random_ua_ratios if weixin_only else config.random_ua_ratios
        ),
        pause_on_aliyun_captcha=bool(getattr(config, "pause_on_aliyun_captcha", True)),
        stop_on_fail_enabled=bool(getattr(config, "fail_stop_enabled", True)),
        answer_rules=copy.deepcopy(list(getattr(config, "answer_rules", []) or [])),
        reverse_fill_spec=copy.deepcopy(reverse_fill_spec),
        psycho_target_alpha=psycho_target_alpha,
        ai_mode="provider",
        ai_system_prompt=str(getattr(config, "ai_system_prompt", "") or "").strip(),
    )
    execution_config.questions_metadata = _build_questions_metadata(questions_info)
    if reverse_fill_spec is not None:
        execution_config.reverse_fill_intent_by_question = {
            int(plan.question_num): resolve_reverse_fill_intent(plan).value
            for plan in reverse_fill_spec.question_plans
        }
    execution_config.provider_question_metadata_map = _build_provider_question_metadata(
        questions_info
    )
    return execution_config


def prepare_execution_artifacts(
    config: RuntimeConfig,
    *,
    fallback_survey_title: str = "",
    stop_signal: threading.Event | None = None,
) -> PreparedExecutionArtifacts:
    if stop_signal is not None and stop_signal.is_set():
        raise RuntimePreparationError("运行准备已取消")
    question_entries = list(getattr(config, "question_entries", []) or [])
    if not question_entries:
        raise RuntimePreparationError(
            "未配置任何题目，请先解析问卷或载入配置",
            log_message="未配置任何题目，无法启动",
        )

    survey_provider = _resolve_survey_provider(config)
    _validate_answer_datetime_window(config, survey_provider)
    try:
        allow_weixin = _check_wjx_survey_page(config, survey_provider, stop_signal)
    except (SurveyProviderStatusError, ValueError, OverflowError) as exc:
        raise RuntimePreparationError(
            str(exc),
            log_message=f"启动前问卷状态检查失败：{exc}",
        ) from exc
    if stop_signal is not None and stop_signal.is_set():
        raise RuntimePreparationError("运行准备已取消")
    if allow_weixin is None:
        allow_weixin = config.allow_weixin

    questions_info = clone_questions_info(
        getattr(config, "questions_info", []) or [],
        default_provider=survey_provider,
    )
    questions_info_inputs = cast(List[SurveyQuestionMeta | dict[str, Any]], list(questions_info))

    runtime_question_entries = [
        replace(entry, question_type="dropdown")
        if entry.question_type == "multilevel_dropdown"
        else entry
        for entry in question_entries
    ]
    validation_error = validate_question_config(runtime_question_entries, questions_info_inputs)
    if validation_error:
        raise RuntimePreparationError(
            f"题目配置存在冲突，无法启动：\n\n{validation_error}",
            log_message=f"题目配置验证失败：{validation_error}",
        )

    try:
        reverse_fill_spec = build_enabled_reverse_fill_spec(
            config,
            questions_info_inputs,
            question_entries,
            cancellation_check=stop_signal.is_set if stop_signal is not None else None,
        )
    except Exception as exc:
        raise RuntimePreparationError(
            str(exc), log_message=f"反填配置验证失败：{exc}", detailed=True
        ) from exc

    if stop_signal is not None and stop_signal.is_set():
        raise RuntimePreparationError("运行准备已取消")

    try:
        set_proxy_occupy_minute_by_answer_duration(
            _resolve_proxy_answer_duration(config),
            survey_provider=survey_provider,
        )
    except Exception:
        logging.debug("同步随机IP占用时长失败", exc_info=True)

    execution_config = _build_execution_config_template(
        config,
        survey_title=_resolve_survey_title(config, fallback_survey_title),
        survey_provider=survey_provider,
        weixin_only=survey_provider == SURVEY_PROVIDER_WJX and allow_weixin is True,
        reverse_fill_spec=reverse_fill_spec,
        questions_info=questions_info,
    )

    try:
        configure_probabilities(
            runtime_question_entries,
            ctx=execution_config,
            reliability_mode_enabled=bool(getattr(config, "reliability_mode_enabled", True)),
        )
    except Exception as exc:
        raise RuntimePreparationError(str(exc), log_message=f"配置题目失败：{exc}") from exc

    return PreparedExecutionArtifacts(
        execution_config_template=execution_config,
        survey_provider=survey_provider,
        question_entries=list(question_entries),
        questions_info=questions_info,
        reverse_fill_spec=reverse_fill_spec,
    )
