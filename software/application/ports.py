from __future__ import annotations

import concurrent.futures
import threading
from collections.abc import Callable, Coroutine, Mapping
from typing import TYPE_CHECKING, Protocol

from software.application.interactions import InteractionRequest

if TYPE_CHECKING:
    from software.core.config.schema import RuntimeConfig
    from software.core.engine.execution_artifacts import PreparedExecutionArtifacts
    from software.core.engine.runtime_control_port import RuntimeControlPort
    from software.core.task import ExecutionConfig, ExecutionState
    from software.network.proxy.session.models import RandomIPSession
    from software.providers.contracts import ProviderParseResult


class RuntimeEnginePort(Protocol):
    @property
    def thread(self) -> threading.Thread | None: ...

    def parse_survey(self, url: str) -> concurrent.futures.Future[ProviderParseResult]: ...

    def start_run(
        self,
        config: ExecutionConfig,
        state: ExecutionState,
        *,
        runtime_bridge: RuntimeControlPort | None = None,
    ) -> concurrent.futures.Future[None]: ...

    def stop_run(self) -> None: ...

    def pause_run(self, reason: str = "") -> None: ...

    def resume_run(self) -> None: ...

    def submit_ui_task[T](
        self,
        task_name: str,
        coro_factory: Callable[[], Coroutine[object, object, T]],
    ) -> concurrent.futures.Future[T]: ...

    def shutdown(self, *, timeout: float = 5.0) -> None: ...


class ConfigRepositoryPort(Protocol):
    def load(self, path: str | None = None, *, strict: bool = False) -> RuntimeConfig: ...

    def save(
        self,
        config: RuntimeConfig,
        path: str | None = None,
        *,
        include_secrets: bool = False,
    ) -> str: ...


class ExecutionPreparerPort(Protocol):
    def __call__(
        self,
        config: RuntimeConfig,
        *,
        fallback_survey_title: str = "",
        stop_signal: threading.Event | None = None,
    ) -> PreparedExecutionArtifacts: ...


class UserInteractionPort(Protocol):
    def request(self, request: InteractionRequest) -> concurrent.futures.Future[bool]: ...

    def cancel_pending(self) -> None: ...


class PreferencesStorePort(Protocol):
    def value(self, key: str, default: object = None, /) -> object: ...

    def setValue(self, key: str, value: object, /) -> None: ...

    def remove(self, key: str, /) -> None: ...

    def sync(self) -> None: ...

    def clear(self) -> None: ...


class AiSettingsPort(Protocol):
    @property
    def providers(self) -> Mapping[str, dict[str, str]]: ...

    def default_system_prompt(self) -> str: ...

    def get_settings(self) -> dict[str, str]: ...

    def save_settings(
        self,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        api_protocol: str | None = None,
        model: str | None = None,
        system_prompt: str | None = None,
    ) -> None: ...

    def update_session(self, config: dict[str, str]) -> dict[str, str]: ...

    def reset_settings(self) -> None: ...

    async def test_connection(self) -> str: ...


class ProxyOperationsPort(Protocol):
    def refresh_random_ip_counter(self, *, ensure_account_session: bool = False) -> None: ...

    def request_toggle_random_ip(
        self,
        enabled: bool,
        *,
        on_done: Callable[[bool], None] | None = None,
    ) -> bool: ...

    def sync_random_ip_counter_from_server(
        self,
        *,
        silent: bool = True,
        min_interval_seconds: float = 0.0,
    ) -> None: ...


class ProxyGatewayPort(Protocol):
    def is_custom_api_active(self) -> bool: ...

    def has_authenticated_session(self) -> bool: ...

    def get_fresh_quota_snapshot(self) -> dict[str, float | bool]: ...

    def get_quota_snapshot(self) -> dict[str, float | bool]: ...

    def get_counter_snapshot_local(self) -> tuple[float, float, bool]: ...

    def load_session_for_startup(self) -> None: ...

    async def sync_quota_snapshot(self, *, emit_logs: bool = True) -> dict[str, float | bool]: ...

    async def ensure_authenticated_session(self) -> RandomIPSession: ...

    def is_quota_exhausted(self, snapshot: Mapping[str, object]) -> bool: ...

    def get_session_snapshot(self) -> dict[str, str | float | bool]: ...

    def format_error(self, error: Exception) -> str: ...
