from unittest.mock import AsyncMock, Mock

import pytest

from software.app import proxy_gateway
from software.app.proxy_gateway import PythonProxyGateway
from software.application.errors import ProxyAuthenticationError
from software.network.proxy.session import RandomIPAuthError


def test_gateway_distinguishes_unknown_quota_from_empty_quota(monkeypatch):
    gateway = PythonProxyGateway()
    snapshot = {"authenticated": True, "quota_known": False, "remaining_quota": 0}
    monkeypatch.setattr(proxy_gateway, "get_session_snapshot", lambda: snapshot)
    monkeypatch.setattr(proxy_gateway, "has_authenticated_session", lambda: True)
    monkeypatch.setattr(proxy_gateway, "is_custom_proxy_api_active", lambda: False)
    assert gateway.has_authenticated_session()
    assert not gateway.is_custom_api_active()
    assert not gateway.is_quota_exhausted(gateway.get_session_snapshot())
    snapshot["quota_known"] = True
    assert gateway.is_quota_exhausted(gateway.get_session_snapshot())
    assert gateway.format_error(ValueError("offline")) == "offline"


@pytest.mark.parametrize(
    ("method", "backend"),
    [
        ("get_quota_snapshot", "get_quota_snapshot"),
        ("get_fresh_quota_snapshot", "get_fresh_quota_snapshot"),
        ("get_counter_snapshot_local", "get_random_ip_counter_snapshot_local"),
        ("load_session_for_startup", "load_session_for_startup"),
        ("sync_quota_snapshot", "sync_quota_snapshot_from_server_async"),
        ("ensure_authenticated_session", "ensure_authenticated_session_async"),
    ],
)
async def test_gateway_preserves_error_detail_and_cause(monkeypatch, method, backend):
    error = RandomIPAuthError(
        "token_exchange_rate_limited", status_code=429, retry_after_seconds=12
    )
    asynchronous = backend.endswith("_async")
    operation = AsyncMock(side_effect=error) if asynchronous else Mock(side_effect=error)
    monkeypatch.setattr(proxy_gateway, backend, operation)
    gateway = PythonProxyGateway()
    with pytest.raises(ProxyAuthenticationError) as caught:
        result = getattr(gateway, method)()
        if asynchronous:
            await result
    translated = caught.value
    assert translated.__cause__ is error
    assert translated.detail == error.detail
    assert translated.status_code == 429
    assert translated.retry_after_seconds == 12
    assert "过于频繁" in gateway.format_error(translated)


async def test_gateway_forwards_quota_refresh_options(monkeypatch):
    quota = {"remaining_quota": 2.5}
    refresh = AsyncMock(return_value=quota)
    monkeypatch.setattr(proxy_gateway, "sync_quota_snapshot_from_server_async", refresh)
    assert await PythonProxyGateway().sync_quota_snapshot(emit_logs=False) == quota
    refresh.assert_awaited_once_with(emit_logs=False)
