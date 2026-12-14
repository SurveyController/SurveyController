from __future__ import annotations

from typing import TypedDict

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta


class RuntimeProgress(TypedDict, total=False):
    current: int
    target: int
    consecutive_failures: int
    device_quota_fail_count: int


class RuntimeThreads(TypedDict, total=False):
    rows: list[dict[str, object]]
    num_threads: int
    per_thread_target: int


class RuntimeInitialization(TypedDict, total=False):
    active: bool
    stage: str


class RuntimeRandomIp(TypedDict, total=False):
    enabled: bool
    loading: bool
    loading_stage: str
    used_quota: float
    total_quota: float
    custom_api: bool


class RuntimeTerminalStop(TypedDict, total=False):
    category: str
    failure_reason: str
    message: str


class RuntimeScheduledState(TypedDict, total=False):
    active: bool
    opens_at: str
    remaining_seconds: float
    stage: str
    status_text: str


class RuntimeSnapshot(TypedDict, total=False):
    phase: str
    phase_code: str
    running: bool
    paused: bool
    pause_reason: str
    pause_reason_code: str
    stopping: bool
    progress: RuntimeProgress
    threads: RuntimeThreads
    initialization: RuntimeInitialization
    scheduled: RuntimeScheduledState
    settings: dict[str, object]
    random_ip: RuntimeRandomIp
    terminal_stop: RuntimeTerminalStop
    progress_kind: dict[str, str]


class SurveySnapshot(TypedDict, total=False):
    phase: str
    url: str
    survey_title: str
    survey_provider: str
    allow_weixin: bool | None
    questions_info: list[SurveyQuestionMeta]
    question_entries: list[QuestionEntry]
    error_code: str
    parse_error: str
    has_question_entries: bool
    scheduled_opens_at: str
    scheduled_server_offset_seconds: float
