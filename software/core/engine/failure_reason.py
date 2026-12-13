from __future__ import annotations

from enum import StrEnum


class FailureReason(StrEnum):
    PROXY_UNAVAILABLE = "proxy_unavailable"
    FILL_FAILED = "fill_failed"
    SUBMISSION_VERIFICATION_REQUIRED = "submission_verification_required"
    SURVEY_PROVIDER_UNAVAILABLE = "survey_provider_unavailable"
    DEVICE_QUOTA_LIMIT = "device_quota_limit"
    USER_STOPPED = "user_stopped"


__all__ = ["FailureReason"]
