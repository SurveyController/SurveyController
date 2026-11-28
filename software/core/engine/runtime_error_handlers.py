from __future__ import annotations

import logging
from typing import Any

from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderUnavailableAtRuntimeError,
)

from software.core.ai.runtime import AIRuntimeError, is_ai_timeout_runtime_error
from software.core.engine.failure_reason import FailureReason
from software.core.task import ExecutionState

AI_FILL_FAIL_THRESHOLD = 5
SUBMISSION_VERIFICATION_STOP_CATEGORY = "submission_verification"
SURVEY_PROVIDER_UNAVAILABLE_STOP_CATEGORY = "survey_provider_unavailable"


def handle_ai_runtime_error(
    exc: AIRuntimeError,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    stop_policy: Any,
    state: ExecutionState,
) -> bool:
    _ = state
    if is_ai_timeout_runtime_error(exc):
        logging.warning("AI 调用超时，本轮丢弃并继续下一轮：%s", exc)
        status_text = "AI超时"
        log_message = (
            f"AI调用超时，本轮按失败处理；连续达到 {AI_FILL_FAIL_THRESHOLD} 次才停止：{exc}"
        )
    else:
        logging.warning("AI 填空失败，本轮丢弃并继续下一轮：%s", exc, exc_info=True)
        status_text = "AI失败"
        log_message = (
            f"AI填空失败，本轮按失败处理；连续达到 {AI_FILL_FAIL_THRESHOLD} 次才停止：{exc}"
        )

    stopped = stop_policy.record_failure(
        stop_signal,
        thread_name=thread_name,
        failure_reason=FailureReason.FILL_FAILED,
        status_text=status_text,
        log_message=log_message,
        threshold_override=AI_FILL_FAIL_THRESHOLD,
        terminal_stop_category="ai_unstable",
        force_stop_when_threshold_reached=True,
        consume_reverse_fill_attempt=False,
    )
    if stopped:
        logging.error("AI 连续失败达到阈值，任务停止：%s", exc, exc_info=True)
    return bool(stopped)


def handle_submission_verification_error(
    exc: SubmissionVerificationRequiredError,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    state: ExecutionState,
) -> bool:
    message = str(exc or "").strip() or "提交触发智能验证，请启用随机 IP 后再试"
    logging.warning("会话[%s]触发提交智能验证：%s", thread_name, message)
    try:
        state.release_joint_sample(thread_name)
    except Exception:
        logging.info("智能验证停止时释放联合信效度样本槽位失败", exc_info=True)
    try:
        state.release_reverse_fill_sample(thread_name, requeue=True)
    except Exception:
        logging.info("智能验证停止时回收反填样本失败", exc_info=True)
    try:
        state.increment_thread_fail(thread_name, status_text="触发智能验证")
    except Exception:
        logging.info("智能验证停止时更新线程状态失败", exc_info=True)
    state.mark_terminal_stop(
        SUBMISSION_VERIFICATION_STOP_CATEGORY,
        failure_reason=FailureReason.SUBMISSION_VERIFICATION_REQUIRED.value,
        message=message,
    )
    stop_signal.set()
    return True


def handle_survey_provider_unavailable_error(
    exc: SurveyProviderUnavailableAtRuntimeError,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    state: ExecutionState,
) -> bool:
    message = str(exc or "").strip() or "问卷当前不可填写"
    logging.warning("会话[%s]发现问卷不可继续：%s", thread_name, message)
    try:
        state.release_joint_sample(thread_name)
    except Exception:
        logging.info("问卷不可继续时释放联合信效度样本槽位失败", exc_info=True)
    try:
        state.release_reverse_fill_sample(thread_name, requeue=True)
    except Exception:
        logging.info("问卷不可继续时回收反填样本失败", exc_info=True)
    try:
        state.increment_thread_fail(thread_name, status_text="问卷不可填写")
    except Exception:
        logging.info("问卷不可继续时更新线程状态失败", exc_info=True)
    state.mark_terminal_stop(
        SURVEY_PROVIDER_UNAVAILABLE_STOP_CATEGORY,
        failure_reason=FailureReason.SURVEY_PROVIDER_UNAVAILABLE.value,
        message=message,
    )
    stop_signal.set()
    return True


__all__ = [
    "AI_FILL_FAIL_THRESHOLD",
    "SUBMISSION_VERIFICATION_STOP_CATEGORY",
    "SURVEY_PROVIDER_UNAVAILABLE_STOP_CATEGORY",
    "handle_ai_runtime_error",
    "handle_submission_verification_error",
    "handle_survey_provider_unavailable_error",
]
