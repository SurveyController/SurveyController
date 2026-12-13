from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from software.application.run_parts.preparation_job import PreparationJob
from software.application.runtime_port import RunRuntimePort
from software.core.config.schema import RuntimeConfig
from software.core.engine.failure_reason import FailureReason
from software.core.engine.run_phases import PauseReason

if TYPE_CHECKING:
    from software.application.run_service import RunApplicationService


def _safe_debug(action: Callable[[], Any], message: str) -> None:
    try:
        action()
    except Exception:
        logging.debug(message, exc_info=True)


class RunLifecycleCoordinator:
    def __init__(self, service: RunApplicationService) -> None:
        self._service = service

    def start_run(self, config: RuntimeConfig) -> None:
        service = self._service
        if service._closing:
            return
        previous_preparation = service._init_gate_thread
        if (
            service.running
            or service._starting
            or service._initializing
            or service._stopping
            or (previous_preparation is not None and previous_preparation.is_alive())
        ):
            logging.warning("任务仍在运行或停止收尾中，忽略重复启动请求")
            return

        service._last_loaded_config = config
        service._state_store.hydrate_from_config(config, emit=True)
        stop_signal = threading.Event()
        service.stop_event = stop_signal
        service._init_gate_stop_event = stop_signal
        service.runtime_port = RunRuntimePort(
            handle_random_ip_submission=service.handle_random_ip_submission,
            lifecycle=service._state_store.lifecycle,
        )
        service._execution_state = None
        service._paused_state = service._stopping = service._terminal_notice_emitted = False
        service._starting = service._initializing = True
        service._state_store.apply_runtime_patch(
            {
                "phase": "initializing",
                "running": False,
                "paused": False,
                "stopping": False,
                "pause_reason": "",
                "pause_reason_code": "",
                "progress": {
                    "current": 0,
                    "target": 0,
                    "consecutive_failures": 0,
                    "device_quota_fail_count": 0,
                },
                "threads": {"rows": [], "num_threads": 0, "per_thread_target": 0},
                "initialization": {"active": True, "stage": "preparing"},
                "terminal_stop": {"category": "", "failure_reason": "", "message": ""},
            }
        )
        job = PreparationJob(
            preparer=service._execution_preparer,
            config=config,
            fallback_survey_title=str(
                service._state_store.get_survey_snapshot().get("survey_title") or ""
            ),
            stop_signal=stop_signal,
            dispatch=service._dispatch,
            on_prepared=lambda prepared: service._complete_preparation(
                config, prepared, stop_signal
            ),
            on_failed=lambda detail: service._fail_start(
                stop_signal, "run_preparation_failed", detail
            ),
        )
        service._preparation_job = job
        service._init_gate_thread = job.thread
        job.start()

    def stop_run(self) -> None:
        service = self._service
        if service._execution_state is not None:
            service._execution_state.mark_terminal_stop(
                "user_stopped", failure_reason=FailureReason.USER_STOPPED.value
            )
        if service._starting and not service.running:
            if service._preparation_job is not None:
                service._preparation_job.cancel()
            else:
                service.stop_event.set()
            if service._init_gate_stop_event is not None:
                service._init_gate_stop_event.set()
            service._prepared_execution_artifacts = None
            service._starting = service._initializing = False
            service._state_store.apply_runtime_patch(
                {
                    "phase": "finished",
                    "running": False,
                    "paused": False,
                    "stopping": False,
                    "terminal_stop": {
                        "category": "user_stopped",
                        "failure_reason": FailureReason.USER_STOPPED.value,
                        "message": "",
                    },
                    "initialization": {"active": False, "stage": ""},
                },
                emit=not service._closing,
            )
            return
        if not service.running:
            return
        _safe_debug(service._async_engine_client.stop_run, "停止 async-first 内核失败")
        service.stop_event.set()
        if service._init_gate_stop_event is not None:
            service._init_gate_stop_event.set()
        _safe_debug(service.runtime_port.resume_run, "停止时恢复暂停状态失败")
        _safe_debug(
            service._async_engine_client.resume_run, "停止时恢复 async-first 内核暂停状态失败"
        )
        service._stopping = True
        service._paused_state = False
        service._state_store.apply_runtime_patch(
            {"phase": "stopping", "running": True, "paused": False, "stopping": True},
            emit=not service._closing,
        )
        service.emit_status_snapshot()

    def pause_run(self, reason: str | PauseReason = "") -> None:
        service = self._service
        if not service.running or service._stopping:
            return
        service._async_engine_client.pause_run(str(reason))
        service.runtime_port.pause_run(reason)
        service._paused_state = True
        service._state_store.lifecycle.pause_reason = str(reason or "")
        service._state_store.lifecycle.pause_reason_code = (
            reason.value if isinstance(reason, PauseReason) else PauseReason.USER.value
        )
        service.emit_status_snapshot()

    def resume_run(self) -> None:
        service = self._service
        if not service.running:
            return
        _safe_debug(service._async_engine_client.resume_run, "恢复 async-first 内核运行失败")
        _safe_debug(service.runtime_port.resume_run, "恢复运行时清除暂停状态失败")
        service._paused_state = False
        service.emit_status_snapshot()


__all__ = ["RunLifecycleCoordinator"]
