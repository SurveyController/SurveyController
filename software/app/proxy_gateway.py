from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from software.application.errors import ProxyAuthenticationError
from software.application.ports import ProxyGatewayPort
from software.network.proxy import is_custom_proxy_api_active
from software.network.proxy.policy.source import get_random_ip_counter_snapshot_local
from software.network.proxy.session import (
    RandomIPAuthError,
    ensure_authenticated_session_async,
    format_random_ip_error,
    get_fresh_quota_snapshot,
    get_quota_snapshot,
    get_session_snapshot,
    has_authenticated_session,
    is_quota_exhausted,
    load_session_for_startup,
    sync_quota_snapshot_from_server_async,
)
from software.network.proxy.session.models import RandomIPSession


def _to_port_error(error: RandomIPAuthError) -> ProxyAuthenticationError:
    return ProxyAuthenticationError(
        error.detail,
        status_code=error.status_code,
        retry_after_seconds=error.retry_after_seconds,
    )


def _call[T](fn: Callable[[], T]) -> T:
    try:
        return fn()
    except RandomIPAuthError as exc:
        raise _to_port_error(exc) from exc


async def _acall[T](coro: Awaitable[T]) -> T:
    try:
        return await coro
    except RandomIPAuthError as exc:
        raise _to_port_error(exc) from exc


class PythonProxyGateway(ProxyGatewayPort):
    def is_custom_api_active(self) -> bool:
        return is_custom_proxy_api_active()

    def has_authenticated_session(self) -> bool:
        return has_authenticated_session()

    def get_fresh_quota_snapshot(self) -> dict[str, float | bool]:
        return _call(get_fresh_quota_snapshot)

    def get_quota_snapshot(self) -> dict[str, float | bool]:
        return _call(get_quota_snapshot)

    def get_counter_snapshot_local(self) -> tuple[float, float, bool]:
        return _call(get_random_ip_counter_snapshot_local)

    def load_session_for_startup(self) -> None:
        _call(load_session_for_startup)

    async def sync_quota_snapshot(self, *, emit_logs: bool = True) -> dict[str, float | bool]:
        return await _acall(sync_quota_snapshot_from_server_async(emit_logs=emit_logs))

    async def ensure_authenticated_session(self) -> RandomIPSession:
        return await _acall(ensure_authenticated_session_async())

    def is_quota_exhausted(self, snapshot: Mapping[str, object]) -> bool:
        return is_quota_exhausted(snapshot)

    def get_session_snapshot(self) -> dict[str, str | float | bool]:
        return get_session_snapshot()

    def format_error(self, error: Exception) -> str:
        if isinstance(error, ProxyAuthenticationError):
            error = RandomIPAuthError(
                error.detail,
                status_code=error.status_code,
                retry_after_seconds=error.retry_after_seconds,
            )
        return format_random_ip_error(error)


__all__ = ["PythonProxyGateway"]
