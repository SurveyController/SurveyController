from __future__ import annotations

from typing import Optional, Protocol

from surveycore.core.engine.stop_signal import StopSignalLike


class RuntimeControlPort(Protocol):
    def on_random_ip_submission(self, stop_signal: Optional[StopSignalLike] = None) -> None: ...


def on_random_ip_submission(
    runtime_port: RuntimeControlPort | None,
    stop_signal: Optional[StopSignalLike],
) -> None:
    if runtime_port is None:
        return
    runtime_port.on_random_ip_submission(stop_signal)


__all__ = [
    "RuntimeControlPort",
    "on_random_ip_submission",
]
