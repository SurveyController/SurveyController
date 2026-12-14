from __future__ import annotations

import logging

from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderUnavailableAtRuntimeError,
)

from software.core.ai.runtime import AIRuntimeError, is_ai_timeout_runtime_error
from software.core.engine.failure_reason import FailureReason
from software.core.engine.run_stop_policy import RunStopPolicy
from software.core.task import ExecutionState

AI_FILL_FAIL_THRESHOLD = 5
SUBMISSION_VERIFICATION_STOP_CATEGORY = "submission_verification"
SURVEY_PROVIDER_UNAVAILABLE_STOP_CATEGORY = "survey_provider_unavailable"


def handle_ai_runtime_error(
    exc: AIRuntimeError,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    stop_policy: RunStopPolicy,
    state: ExecutionState,
) -> bool:
    del state
    is_timeout = is_ai_timeout_runtime_error(exc)
    if is_timeout:
        logging.warning("AI 调用超时，本轮丢弃并继续下一轮：%s", exc)
    else:
        logging.warning("AI 填空失败，本轮丢弃并继续下一轮：%s", exc, exc_info=True)
    label = "AI调用超时" if is_timeout else "AI填空失败"
    stopped = stop_policy.record_failure(
        stop_signal,
        thread_name=thread_name,
        failure_reason=FailureReason.FILL_FAILED,
        status_text="AI超时" if is_timeout else "AI失败",
        log_message=f"{label}，本轮按失败处理；连续达到 {AI_FILL_FAIL_THRESHOLD} 次才停止：{exc}",
        threshold_override=AI_FILL_FAIL_THRESHOLD,
        terminal_stop_category="ai_unstable",
        force_stop_when_threshold_reached=True,
        consume_reverse_fill_attempt=False,
    )
    if stopped:
        logging.error("AI 连续失败达到阈值，任务停止：%s", exc, exc_info=True)
    return bool(stopped)


def _stop_on_terminal_error(
    exc: BaseException,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    state: ExecutionState,
    default_message: str,
    warn_label: str,
    status_text: str,
    context_label: str,
    category: str,
    failure_reason: FailureReason,
) -> bool:
    message = str(exc or "").strip() or default_message
    logging.warning("会话[%s]%s：%s", thread_name, warn_label, message)
    for action, suffix in (
        (lambda: state.release_joint_sample(thread_name), "释放联合信效度样本槽位失败"),
        (lambda: state.release_reverse_fill_sample(thread_name, requeue=True), "回收反填样本失败"),
        (
            lambda: state.increment_thread_fail(thread_name, status_text=status_text),
            "更新线程状态失败",
        ),
    ):
        try:
            action()
        except Exception:
            logging.info("%s%s", context_label, suffix, exc_info=True)
    state.mark_terminal_stop(category, failure_reason=failure_reason.value, message=message)
    stop_signal.set()
    return True


def handle_submission_verification_error(
    exc: SubmissionVerificationRequiredError,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    state: ExecutionState,
) -> bool:
    return _stop_on_terminal_error(
        exc,
        stop_signal,
        thread_name=thread_name,
        state=state,
        default_message="提交触发智能验证，请启用随机 IP 后再试",
        warn_label="触发提交智能验证",
        status_text="触发智能验证",
        context_label="智能验证停止时",
        category=SUBMISSION_VERIFICATION_STOP_CATEGORY,
        failure_reason=FailureReason.SUBMISSION_VERIFICATION_REQUIRED,
    )


def handle_survey_provider_unavailable_error(
    exc: SurveyProviderUnavailableAtRuntimeError,
    stop_signal: StopSignalLike,
    *,
    thread_name: str,
    state: ExecutionState,
) -> bool:
    return _stop_on_terminal_error(
        exc,
        stop_signal,
        thread_name=thread_name,
        state=state,
        default_message="问卷当前不可填写",
        warn_label="发现问卷不可继续",
        status_text="问卷不可填写",
        context_label="问卷不可继续时",
        category=SURVEY_PROVIDER_UNAVAILABLE_STOP_CATEGORY,
        failure_reason=FailureReason.SURVEY_PROVIDER_UNAVAILABLE,
    )


__all__ = [
    "AI_FILL_FAIL_THRESHOLD",
    "SUBMISSION_VERIFICATION_STOP_CATEGORY",
    "SURVEY_PROVIDER_UNAVAILABLE_STOP_CATEGORY",
    "handle_ai_runtime_error",
    "handle_submission_verification_error",
    "handle_survey_provider_unavailable_error",
]
