from __future__ import annotations

from enum import StrEnum


class PauseReason(StrEnum):
    USER = "user"
    PROXY_UNAVAILABLE = "proxy_unavailable"
    QUOTA = "quota"


class ProgressKind(StrEnum):
    WAITING = "waiting"
    PREPARING = "preparing"
    SUBMITTING = "submitting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


__all__ = ["PauseReason", "ProgressKind"]
