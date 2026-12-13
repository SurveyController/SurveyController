from __future__ import annotations

from typing import Protocol

from surveycore.core.engine.stop_signal import StopSignalLike


class RuntimeControlPort(Protocol):
    def on_random_ip_submission(self, stop_signal: StopSignalLike | None = None) -> None: ...


def on_random_ip_submission(
    runtime_port: RuntimeControlPort | None,
    stop_signal: StopSignalLike | None,
) -> None:
    if runtime_port is None:
        return
    runtime_port.on_random_ip_submission(stop_signal)


__all__ = [
    "RuntimeControlPort",
    "on_random_ip_submission",
]
