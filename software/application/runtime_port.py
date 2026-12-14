from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from surveycore.core.engine.stop_signal import StopSignalLike

from software.application.run_state_store import RunLifecycleState
from software.core.engine.run_phases import PauseReason
from software.core.engine.runtime_control_port import RuntimeControlPort


class RunRuntimePort(RuntimeControlPort):
    def __init__(
        self,
        *,
        handle_random_ip_submission: Callable[..., None],
        lifecycle: RunLifecycleState | None = None,
    ) -> None:
        self._lifecycle = lifecycle or RunLifecycleState()
        self._handle_random_ip_submission = handle_random_ip_submission

    def pause_run(self, reason: str | PauseReason = "") -> None:
        self._lifecycle.pause(
            str(reason or ""),
            reason.value if isinstance(reason, PauseReason) else PauseReason.USER.value,
        )

    def resume_run(self) -> None:
        self._lifecycle.resume()

    def is_paused(self) -> bool:
        return bool(self._lifecycle.paused)

    def on_random_ip_submission(self, stop_signal: StopSignalLike | None = None) -> None:
        signal = stop_signal if isinstance(stop_signal, threading.Event) else None
        try:
            self._handle_random_ip_submission(stop_signal=signal)
        except Exception:
            logging.info("处理随机IP提交流程失败", exc_info=True)


__all__ = ["RunRuntimePort"]
