from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

from surveycore.core.engine.async_events import AsyncRunContext, ThreadEventProxy
from surveycore.core.engine.async_scheduler import AsyncScheduler
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderUnavailableAtRuntimeError,
)
from surveycore.providers.http_progress import update_http_submit_step

import software.network.http as http_client
from software.core.ai.runtime import AIRuntimeError
from software.core.engine.async_http_submitter import AsyncHttpSubmitter
from software.core.engine.async_proxy_session import AsyncProxySession
from software.core.engine.async_round_resources import (
    JOINT_PRE_ANSWER_ATTEMPT_REQUEUE_DELAY_SECONDS,
    JOINT_PRE_ANSWER_TIMEOUT,
    AsyncRoundResources,
)
from software.core.engine.failure_reason import FailureReason
from software.core.engine.run_phases import ProgressKind
from software.core.engine.run_stop_policy import RunStopPolicy
from software.core.engine.runtime_control_port import RuntimeControlPort
from software.core.engine.runtime_error_handlers import (
    handle_ai_runtime_error as _handle_ai_runtime_error_impl,
)
from software.core.engine.runtime_error_handlers import (
    handle_submission_verification_error,
    handle_survey_provider_unavailable_error,
)
from software.core.engine.submission_attempt import AttemptState, SubmissionAttempt
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http.submission import SubmissionConnectionError
from software.network.proxy.api import ProxyApiFatalError
from software.network.session_policy import (
    SubmitProxyUnavailableError,
    _discard_unresponsive_proxy,
    _mark_proxy_temporarily_bad,
    acquire_submit_proxy,
    release_submit_proxy,
)
from software.providers.contracts import ProviderSubmissionRejectedError

_NETWORK_RETRY_DELAY_SECONDS = 1.0
_UNKNOWN_SUBMISSION_STOP_THRESHOLD = 5


class AsyncSlotRunner:
    def __init__(
        self,
        *,
        slot_id: int,
        config: ExecutionConfig,
        state: ExecutionState,
        run_context: AsyncRunContext,
        scheduler: AsyncScheduler,
        runtime_bridge: RuntimeControlPort | None = None,
        precomputed_block_reason: str | None = None,
    ) -> None:
        self.slot_id = max(1, int(slot_id or 1))
        self.slot_label = f"Slot-{self.slot_id}"
        self.config = config
        self.state = state
        self.run_context = run_context
        self.scheduler = scheduler
        self.runtime_bridge = runtime_bridge
        self._precomputed_block_reason = precomputed_block_reason
        self.stop_proxy = ThreadEventProxy(run_context.stop_event, loop=asyncio.get_running_loop())
        self.stop_policy = RunStopPolicy(config, state, runtime_bridge)
        self.proxy_session = AsyncProxySession(state=state)
        self.round_resources = AsyncRoundResources(
            config=config,
            state=state,
            slot_label=self.slot_label,
            stop_requested=self.run_context.stop_requested,
            should_stop_loop=self._should_stop_loop,
            set_stop_requested=self.run_context.stop_event.set,
            update_status=self._update_status,
        )
        self.http_submitter = AsyncHttpSubmitter(
            config=config,
            state=state,
            slot_label=self.slot_label,
        )

    def _update_status(self, status_text: str, *, running: bool = True) -> None:
        try:
            self._set_progress_kind(ProgressKind.PREPARING if running else ProgressKind.WAITING)
            self.state.update_thread_status(self.slot_label, status_text, running=running)
        except Exception:
            logging.info("更新 slot 状态失败：%s", status_text, exc_info=True)

    def _update_step(self, status_text: str) -> None:
        try:
            self._set_progress_kind(ProgressKind.SUBMITTING)
            self.state.update_thread_step(
                self.slot_label, 0, 0, status_text=status_text, running=True
            )
        except Exception:
            logging.info("更新 slot 步骤失败：%s", status_text, exc_info=True)

    def _set_progress_kind(self, progress_kind: ProgressKind) -> None:
        with self.state.lock:
            self.state.progress_kind_by_thread[self.slot_label] = progress_kind.value

    async def _update_http_step(self, status_text: str) -> None:
        await update_http_submit_step(self.state, self.slot_label, status_text)

    def _has_reached_max_submit_attempts(self) -> bool:
        limit = max(0, int(getattr(self.config, "max_submit_attempts", 0) or 0))
        if limit <= 0:
            return False
        with self.state.lock:
            return int(getattr(self.state, "submit_attempt_count", 0) or 0) >= limit

    def _consume_submit_attempt(self) -> bool:
        limit = max(0, int(getattr(self.config, "max_submit_attempts", 0) or 0))
        with self.state.lock:
            current = int(getattr(self.state, "submit_attempt_count", 0) or 0)
            if limit > 0 and current >= limit:
                return False
            self.state.submit_attempt_count = current + 1
            return True

    async def _should_stop_loop(self) -> bool:
        await self.run_context.wait_if_paused()
        if self.run_context.stop_requested():
            return True
        with self.state.lock:
            target_reached = bool(
                self.config.target_num > 0 and self.state.cur_num >= self.config.target_num
            )
        if target_reached:
            self.stop_policy.trigger_target_reached_stop(self.stop_proxy)
            return True
        if self._has_reached_max_submit_attempts():
            self.run_context.stop_event.set()
            return True
        return False

    async def _acquire_dispatch_token(self) -> int | None:
        acquire_task = asyncio.create_task(self.scheduler.acquire())
        stop_task = asyncio.create_task(self.run_context.stop_event.wait())
        try:
            try:
                await asyncio.wait((acquire_task, stop_task), return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (acquire_task, stop_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(acquire_task, stop_task, return_exceptions=True)
        except asyncio.CancelledError:
            if not acquire_task.cancelled() and acquire_task.exception() is None:
                token_id = acquire_task.result()
                if token_id is not None:
                    await self.scheduler.release(token_id, requeue=False)
            raise
        if acquire_task.cancelled():
            return None
        token_id = acquire_task.result()
        if self.run_context.stop_requested():
            if token_id is not None:
                await self.scheduler.release(token_id, requeue=False)
            return None
        return token_id

    def _resolve_dispatch_delay_seconds(self) -> float:
        min_wait, max_wait = self.config.submit_interval_range_seconds
        if max_wait <= 0:
            return 0.0
        if max_wait == min_wait:
            return float(min_wait)
        return float(random.uniform(min_wait, max_wait))

    def _resolve_finished_status_text(self) -> str:
        if self.run_context.stop_requested():
            try:
                terminal_category = str(self.state.get_terminal_stop_snapshot()[0] or "").strip()
            except Exception:
                terminal_category = ""
            if terminal_category == "target_reached":
                return "已完成"
        return "已停止"

    def _requires_joint_sample(self) -> bool:
        return self.round_resources.requires_joint_sample()

    async def _prepare_round_context(self) -> bool:
        return await self.round_resources.prepare_round_context()

    def _release_round_resources(self, *, requeue_reverse_fill: bool) -> None:
        self.round_resources.release_round_resources(requeue_reverse_fill=requeue_reverse_fill)

    async def _select_session_proxy_and_ua(self) -> tuple[str | None, str | None]:
        return None, await self.proxy_session.select_user_agent()

    def _release_session_proxy(self) -> None:
        self.proxy_session.release_current_proxy()

    async def _run_pre_answer_step_with_joint_lease(self, label: str, operation: Any) -> Any:
        return await self.round_resources.run_pre_answer_step_with_joint_lease(label, operation)

    def _handle_proxy_unavailable(self, *, status_text: str, log_message: str) -> bool:
        stopped = self.stop_policy.record_failure(
            self.stop_proxy,
            thread_name=self.slot_label,
            failure_reason=FailureReason.PROXY_UNAVAILABLE,
            status_text=status_text,
            log_message=log_message,
            threshold_override=self.stop_policy.proxy_unavailable_threshold(),
            terminal_stop_category="proxy_unavailable_threshold",
            consume_reverse_fill_attempt=False,
        )
        if stopped:
            self.run_context.stop_event.set()
            return True
        return False

    async def _handle_ai_runtime_error(self, exc: AIRuntimeError) -> bool:
        return _handle_ai_runtime_error_impl(
            exc,
            self.stop_proxy,
            thread_name=self.slot_label,
            stop_policy=self.stop_policy,
            state=self.state,
        )

    async def _handle_submission_verification_error(
        self, exc: SubmissionVerificationRequiredError
    ) -> bool:
        if self.config.random_proxy_ip_enabled and self.proxy_session.proxy_address:
            try:
                _mark_proxy_temporarily_bad(self.state, self.proxy_session.proxy_address)
            except Exception:
                logging.info("标记风控代理失败", exc_info=True)
            stopped = self.stop_policy.record_failure(
                self.stop_proxy,
                thread_name=self.slot_label,
                failure_reason=FailureReason.SUBMISSION_VERIFICATION_REQUIRED,
                status_text="触发验证，换IP",
                log_message=f"当前随机 IP 触发问卷星智能验证，本轮丢弃并更换 IP：{exc}",
                terminal_stop_category="submission_verification_threshold",
                force_stop_when_threshold_reached=True,
                consume_reverse_fill_attempt=False,
            )
            if stopped:
                self.run_context.stop_event.set()
            return bool(stopped)
        return handle_submission_verification_error(
            exc,
            self.stop_proxy,
            thread_name=self.slot_label,
            state=self.state,
        )

    async def _handle_survey_provider_unavailable_error(
        self, exc: SurveyProviderUnavailableAtRuntimeError
    ) -> bool:
        return handle_survey_provider_unavailable_error(
            exc,
            self.stop_proxy,
            thread_name=self.slot_label,
            state=self.state,
        )

    def _block_http_runtime(self, reason: str) -> None:
        message = str(reason or "").strip() or "当前问卷不支持纯 HTTP 提交"
        logging.error("会话[%s]已阻止纯 HTTP 提交：%s", self.slot_label, message)
        self._update_status("纯 HTTP 不支持", running=False)
        self.stop_policy.record_failure(
            self.stop_proxy,
            thread_name=self.slot_label,
            failure_reason=FailureReason.FILL_FAILED,
            status_text="纯 HTTP 不支持",
            log_message=message,
            terminal_stop_category="http_runtime_only",
            force_stop_when_threshold_reached=True,
            consume_reverse_fill_attempt=False,
        )
        self.state.mark_terminal_stop(
            "http_runtime_only",
            failure_reason=FailureReason.FILL_FAILED.value,
            message=message,
        )
        self.run_context.stop_event.set()

    def _mark_http_submit_success(self) -> bool:
        return self.stop_policy.record_success(self.stop_proxy, thread_name=self.slot_label)

    def _mark_submission_result_unknown(
        self, attempt: SubmissionAttempt, exc: BaseException
    ) -> bool:
        attempt.resolve(AttemptState.UNKNOWN)
        self._set_progress_kind(ProgressKind.UNKNOWN)
        error_type = type(exc).__name__
        detail = f"{error_type}: {exc}" if str(exc) else error_type
        with self.state.submission_attempt_lock:
            self.state.release_joint_sample(self.slot_label)
            self.state.release_reverse_fill_sample(self.slot_label, requeue=False)
            self.state.increment_thread_fail(self.slot_label, status_text="提交结果未知，已丢弃")
            if self.run_context.stop_requested():
                logging.warning(
                    "会话[%s] 停止时提交结果未知，本份已丢弃：%s", self.slot_label, detail
                )
                return True
            self.state.consecutive_unknown_submissions += 1
            consecutive = self.state.consecutive_unknown_submissions
            logging.warning(
                "会话[%s] 提交结果未知，本份已丢弃，连续 %s/%s 份：%s",
                self.slot_label,
                consecutive,
                _UNKNOWN_SUBMISSION_STOP_THRESHOLD,
                detail,
            )
            if consecutive >= _UNKNOWN_SUBMISSION_STOP_THRESHOLD:
                message = f"连续 {consecutive} 份提交结果未知，已停止任务：{detail}"
                logging.critical("%s", message)
                self.state.mark_terminal_stop("submission_result_unknown", message=message)
                self.run_context.stop_event.set()
                return True
        return False

    def _handle_http_transport_error(self, exc: BaseException) -> bool:
        proxy_address = self.proxy_session.proxy_address
        if proxy_address and isinstance(exc, SubmissionConnectionError) and not exc.pool_timeout:
            _discard_unresponsive_proxy(self.state, proxy_address)
        return self._handle_proxy_unavailable(
            status_text="代理连接失败，等待重试" if proxy_address else "网络请求失败，等待重试",
            log_message=f"HTTP 请求失败，本轮可重试：{type(exc).__name__} {exc}",
        )

    async def _run_http_runtime(self) -> None:
        self._update_status("HTTP 会话启动", running=True)
        while True:
            if await self._should_stop_loop():
                break
            token_id = await self._acquire_dispatch_token()
            if token_id is None:
                break
            should_requeue_dispatch = True
            dispatch_delay_seconds = 0.0
            attempt = SubmissionAttempt()
            try:
                await self._update_http_step("准备请求")
                if not await self._prepare_round_context():
                    should_requeue_dispatch = False
                    break

                ua_result = await self._run_pre_answer_step_with_joint_lease(
                    "准备会话",
                    self._select_session_proxy_and_ua,
                )
                if ua_result is JOINT_PRE_ANSWER_TIMEOUT:
                    dispatch_delay_seconds = JOINT_PRE_ANSWER_ATTEMPT_REQUEUE_DELAY_SECONDS
                    continue
                _proxy_address, ua_value = ua_result
                ua_profile = self.proxy_session.user_agent_profile
                if self.run_context.stop_requested():
                    should_requeue_dispatch = False
                    break

                try:
                    marked_answering = self.state.mark_joint_sample_answering(self.slot_label)
                except Exception:
                    logging.info("标记联合信效度槽位进入答题失败", exc_info=True)
                    marked_answering = False
                if self._requires_joint_sample() and not marked_answering:
                    logging.warning(
                        "会话[%s]进入 HTTP 答题前发现联合信效度槽位已释放，本轮放弃并重试",
                        self.slot_label,
                    )
                    self._release_round_resources(requeue_reverse_fill=True)
                    dispatch_delay_seconds = JOINT_PRE_ANSWER_ATTEMPT_REQUEUE_DELAY_SECONDS
                    continue

                async def submit_proxy_lease_factory(current_attempt: SubmissionAttempt = attempt):
                    if self.config.random_proxy_ip_enabled:
                        await self._update_http_step("获取提交代理")
                    submit_proxy = await acquire_submit_proxy(
                        self.state,
                        self.slot_label,
                        stop_signal=self.stop_proxy,
                        wait=bool(self.config.random_proxy_ip_enabled),
                    )
                    current_attempt.begin_submission()
                    self.proxy_session.set_current_submit_proxy(submit_proxy.address)
                    return submit_proxy

                if not self._consume_submit_attempt():
                    self._release_round_resources(requeue_reverse_fill=True)
                    should_requeue_dispatch = False
                    self.run_context.stop_event.set()
                    break

                finished = await self.http_submitter.submit(
                    stop_signal=self.stop_proxy,
                    proxy_address=None,
                    user_agent=ua_value,
                    user_agent_profile=ua_profile,
                    submit_proxy_lease_factory=submit_proxy_lease_factory,
                )
                if not finished:
                    if attempt.state is AttemptState.SUBMITTING:
                        attempt.resolve(AttemptState.REJECTED)
                    self._release_round_resources(requeue_reverse_fill=True)
                    if self.run_context.stop_requested():
                        should_requeue_dispatch = False
                        break
                    continue

                if attempt.state is AttemptState.PREPARING:
                    attempt.begin_submission()
                attempt.resolve(AttemptState.COMMITTED)
                self._set_progress_kind(ProgressKind.SUCCEEDED)
                should_stop = self._mark_http_submit_success()
                if should_stop or self.run_context.stop_requested():
                    should_requeue_dispatch = False
                    break
                with self.state.lock:
                    should_requeue_dispatch = bool(
                        self.config.target_num <= 0
                        or self.config.target_num - self.state.cur_num
                        >= max(1, int(self.config.num_threads or 1))
                    )
                if not should_requeue_dispatch:
                    break
                dispatch_delay_seconds = self._resolve_dispatch_delay_seconds()
                if dispatch_delay_seconds > 0:
                    self._update_step("等待提交间隔")
            except asyncio.CancelledError:
                should_requeue_dispatch = False
                raise
            except ProxyApiFatalError:
                self.run_context.stop_event.set()
                should_requeue_dispatch = False
                break
            except SubmitProxyUnavailableError as exc:
                self._release_round_resources(requeue_reverse_fill=True)
                dispatch_delay_seconds = _NETWORK_RETRY_DELAY_SECONDS
                if self._handle_proxy_unavailable(
                    status_text="代理获取失败",
                    log_message=f"提交前未获取到随机 IP，本轮跳过提交：{exc}",
                ):
                    should_requeue_dispatch = False
                    break
            except AIRuntimeError as exc:
                if await self._handle_ai_runtime_error(exc):
                    should_requeue_dispatch = False
                    break
                self._release_round_resources(requeue_reverse_fill=True)
            except SubmissionVerificationRequiredError as exc:
                if await self._handle_submission_verification_error(exc):
                    should_requeue_dispatch = False
                    break
                self._release_round_resources(requeue_reverse_fill=True)
            except SurveyProviderUnavailableAtRuntimeError as exc:
                if await self._handle_survey_provider_unavailable_error(exc):
                    should_requeue_dispatch = False
                    break
                self._release_round_resources(requeue_reverse_fill=True)
            except http_client.TransportError as exc:
                if attempt.state is AttemptState.SUBMITTING and not isinstance(
                    exc, SubmissionConnectionError
                ):
                    if self._mark_submission_result_unknown(attempt, exc):
                        should_requeue_dispatch = False
                        break
                    continue
                dispatch_delay_seconds = _NETWORK_RETRY_DELAY_SECONDS
                if self._handle_http_transport_error(exc):
                    should_requeue_dispatch = False
                    break
                self._release_round_resources(requeue_reverse_fill=True)
            except Exception as exc:
                if self.run_context.stop_requested():
                    should_requeue_dispatch = False
                    break
                logging.exception("HTTP 会话[%s]运行异常", self.slot_label)
                if attempt.state is AttemptState.SUBMITTING:
                    attempt.resolve(AttemptState.REJECTED)
                    self._set_progress_kind(ProgressKind.FAILED)
                if self.stop_policy.record_failure(
                    self.stop_proxy,
                    thread_name=self.slot_label,
                    failure_reason=FailureReason.FILL_FAILED,
                    log_message=f"HTTP 提交失败，本轮按失败处理：{exc}",
                    consume_reverse_fill_attempt=isinstance(exc, ProviderSubmissionRejectedError),
                ):
                    should_requeue_dispatch = False
                    break
                self._release_round_resources(requeue_reverse_fill=True)
            finally:
                if self._has_reached_max_submit_attempts():
                    should_requeue_dispatch = False
                    if not self.run_context.stop_requested():
                        self.run_context.stop_event.set()
                if self.proxy_session.proxy_address:
                    release_submit_proxy(
                        self.state, self.slot_label, self.proxy_session.proxy_address
                    )
                self._release_session_proxy()
                await self.scheduler.release(
                    int(token_id),
                    requeue=bool(should_requeue_dispatch and not self.run_context.stop_requested()),
                    delay_seconds=dispatch_delay_seconds,
                )

    async def run(self) -> None:
        try:
            block_reason = (
                self._precomputed_block_reason
                if self._precomputed_block_reason is not None
                else self.http_submitter.resolve_block_reason()
            )
            if block_reason:
                self._block_http_runtime(block_reason)
                return
            await self._run_http_runtime()
        finally:
            self.state.release_joint_sample(self.slot_label)
            self.state.release_reverse_fill_sample(self.slot_label, requeue=True)
            self.state.mark_thread_finished(
                self.slot_label, status_text=self._resolve_finished_status_text()
            )


__all__ = ["AsyncSlotRunner"]
