from __future__ import annotations

import asyncio
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import cast

from surveycore.core.task import (
    ExecutionConfig as CoreExecutionConfig,
)
from surveycore.core.task import (
    ExecutionState as CoreExecutionState,
)
from surveycore.core.task.progress_state import ThreadProgressState
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.task.proxy_state import ProxyLease, ProxyRuntimeMixin

__all__ = ["ExecutionConfig", "ExecutionState", "ProxyLease", "ThreadProgressState"]


@dataclass
class ExecutionConfig(CoreExecutionConfig):
    random_proxy_ip_enabled: bool = False
    proxy_source: str = "default"
    proxy_ip_pool: deque[ProxyLease] = field(default_factory=deque)
    reverse_fill_intent_by_question: dict[int, str] = field(default_factory=dict)
    max_submit_attempts: int = 0
    _wjx_questions_cache: (
        tuple[tuple[int, int], list[SurveyQuestionMeta], bool, str, int] | None
    ) = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        from software.core.ai.runtime import generate_ai_answer_with_retry

        self.ai_mode = "provider"
        if self.answer_generator is None:
            self.answer_generator = generate_ai_answer_with_retry


@dataclass
class ExecutionState(ProxyRuntimeMixin, CoreExecutionState):
    config: CoreExecutionConfig = field(default_factory=ExecutionConfig)
    device_quota_fail_count: int = 0
    consecutive_unknown_submissions: int = 0
    submit_attempt_count: int = 0
    proxy_waiting_threads: int = 0
    proxy_in_use_by_thread: dict[str, ProxyLease] = field(default_factory=dict)
    successful_proxy_addresses: set[str] = field(default_factory=set)
    proxy_cooldown_until_by_address: dict[str, float] = field(default_factory=dict)
    _runtime_async_event: asyncio.Event | None = field(default=None, init=False, repr=False)
    _runtime_async_event_loop: asyncio.AbstractEventLoop | None = field(
        default=None, init=False, repr=False
    )
    progress_kind_by_thread: dict[str, str] = field(default_factory=dict)
    http_submit_step_min_visible_seconds: float | None = 0.0
    proxy_fetch_async_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock, init=False, repr=False
    )
    submission_attempt_lock: threading.RLock = field(
        default_factory=threading.RLock,
        init=False,
        repr=False,
    )

    set_ai_prefill_answers = CoreExecutionState.set_free_ai_prefill_answers
    get_ai_prefill_answer = CoreExecutionState.get_free_ai_prefill_answer
    clear_ai_prefill_answers = CoreExecutionState.clear_free_ai_prefill_answers
    set_ai_option_fill_prefill_answers = CoreExecutionState.set_free_ai_option_fill_prefill_answers
    get_ai_option_fill_prefill_answer = CoreExecutionState.get_free_ai_option_fill_prefill_answer

    @property
    def app_config(self) -> ExecutionConfig:
        return cast(ExecutionConfig, self.config)

    def __setattr__(self, name: str, value: object) -> None:
        if name in _EXECUTION_STATE_FIELD_NAMES:
            object.__setattr__(self, name, value)
            return
        if name in _EXECUTION_CONFIG_FIELD_NAMES:
            raise AttributeError(
                f"ExecutionState 不允许直接设置配置字段 '{name}'，请改用 state.config.{name}"
            )
        object.__setattr__(self, name, value)


_EXECUTION_CONFIG_FIELD_NAMES = frozenset(ExecutionConfig.__dataclass_fields__)
_EXECUTION_STATE_FIELD_NAMES = frozenset(ExecutionState.__dataclass_fields__)
