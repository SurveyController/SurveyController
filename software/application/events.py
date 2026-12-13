from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import wraps
from typing import Any


class ApplicationEventType(StrEnum):
    RUN_FAILED = "run_failed"
    RUN_FINISHED = "run_finished"
    AI_UNSTABLE = "ai_unstable"
    SUBMISSION_VERIFICATION_REQUIRED = "submission_verification_required"
    SCHEDULED_MANUAL_COMPLETION_REQUIRED = "scheduled_manual_completion_required"


@dataclass(frozen=True)
class ApplicationEvent:
    type: ApplicationEventType
    payload: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": str(self.type), **dict(self.payload)}


def event_payload(
    event_type: ApplicationEventType | str,
    **payload: Any,
) -> ApplicationEvent:
    return ApplicationEvent(type=ApplicationEventType(event_type), payload=payload)


def dispatch_once(
    dispatch: Callable[[Callable[[], None]], None], callback: Callable[[], None]
) -> None:
    started = False

    @wraps(callback)
    def invoke() -> None:
        nonlocal started
        started = True
        callback()

    try:
        dispatch(invoke)
    except RuntimeError:
        if started:
            raise
        logging.warning("派发应用状态更新失败", exc_info=True)
        invoke()


__all__ = ["ApplicationEvent", "ApplicationEventType", "dispatch_once", "event_payload"]
