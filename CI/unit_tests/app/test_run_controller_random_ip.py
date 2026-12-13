from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock

from software.application.errors import ProxyAuthenticationError
from software.application.run_parts.runtime_random_ip import RandomIpRuntimeService


def _make_adapter():
    ad = SimpleNamespace(enabled=True, open_quota_calls=0, messages=[], counters=[], loading=[])
    ad.notify = lambda code, detail="", *, level="info": ad.messages.append((code, detail, level))
    ad.update_random_ip_counter = lambda u, t, api: ad.counters.append((u, t, api))
    ad.set_random_ip_enabled = lambda e: setattr(ad, "enabled", bool(e))
    ad.set_random_ip_loading = lambda ld, msg="": ad.loading.append((bool(ld), str(msg)))

    def req_quota():
        ad.open_quota_calls += 1
        fut: Future[bool] = Future()
        fut.set_result(True)
        return fut

    ad.request_quota = req_quota
    return ad


class _FakeController(RandomIpRuntimeService):
    def __init__(self) -> None:
        self.adapter = _make_adapter()
        snap = {"used_quota": 1, "remaining_quota": 4, "total_quota": 5}
        self._proxy_gateway = SimpleNamespace(
            is_custom_api_active=lambda: False,
            has_authenticated_session=lambda: False,
            get_fresh_quota_snapshot=lambda: dict(snap),
            get_quota_snapshot=lambda: dict(snap),
            get_counter_snapshot_local=lambda: (1, 5, False),
            load_session_for_startup=lambda: None,
            sync_quota_snapshot=AsyncMock(return_value=dict(snap)),
            ensure_authenticated_session=AsyncMock(
                return_value=SimpleNamespace(total_quota=5, used_quota=1)
            ),
            is_quota_exhausted=lambda _s: False,
            get_session_snapshot=lambda: {"authenticated": True},
            format_error=str,
        )
        self._async_engine_client = SimpleNamespace(submit_ui_task=self._submit_ui_task)
        self._random_ip_server_sync_lock = threading.Lock()
        self._random_ip_server_sync_active = False
        self._random_ip_last_server_sync_at = 0.0
        self._random_ip_background_threads: set[threading.Thread] = set()
        self._random_ip_background_threads_lock = threading.Lock()
        self.loading_events: list[tuple[bool, str]] = []

    def _submit_ui_task(self, _task_name, coro_factory):
        fut: Future[object] = Future()
        try:
            fut.set_result(asyncio.run(coro_factory()))
        except Exception as exc:
            fut.set_exception(exc)
        return fut

    def notify_random_ip_loading(self, loading: bool, message: str = "") -> None:
        self.loading_events.append((bool(loading), str(message)))

    def parent(self):
        return None

    def wait_random_ip_tasks(self, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            if not self.collect_random_ip_background_threads():
                return
            time.sleep(0.01)
        raise AssertionError("随机IP后台任务未按时结束")


def _patch_gw(monkeypatch, ctrl: _FakeController, **attrs) -> None:
    for name, value in attrs.items():
        monkeypatch.setattr(ctrl._proxy_gateway, name, value)


def test_invalid_access_token_does_not_reconnect_and_toggle_paths(monkeypatch) -> None:
    ctrl = _FakeController()
    _patch_gw(
        monkeypatch,
        ctrl,
        has_authenticated_session=lambda: True,
        sync_quota_snapshot=AsyncMock(side_effect=ProxyAuthenticationError("invalid_access_token")),
        ensure_authenticated_session=lambda: (_ for _ in ()).throw(AssertionError("no reconnect")),
    )
    ctrl.sync_random_ip_counter_from_server(adapter=ctrl.adapter)
    ctrl.wait_random_ip_tasks()
    assert ctrl.adapter.counters[-1] == (1.0, 5.0, False)

    ctrl2 = _FakeController()
    _patch_gw(monkeypatch, ctrl2, is_custom_api_active=lambda: True)
    assert ctrl2.submit_toggle_random_ip(True, adapter=ctrl2.adapter).result() is True
    assert ctrl2.adapter.enabled and ctrl2.adapter.counters[-1][2] is True

    sync_ok = AsyncMock(return_value={"used_quota": 2, "remaining_quota": 6, "total_quota": 8})
    monkeypatch.setattr(ctrl2, "_ensure_random_ip_ready_async", AsyncMock(return_value=True))
    _patch_gw(
        monkeypatch,
        ctrl2,
        is_custom_api_active=lambda: False,
        get_counter_snapshot_local=lambda: (1, 8, False),
        sync_quota_snapshot=sync_ok,
    )
    assert ctrl2.submit_toggle_random_ip(True, adapter=ctrl2.adapter).result() is True
    assert ctrl2.adapter.enabled and ctrl2.adapter.counters[-1] == (2.0, 8.0, False)
    sync_ok.assert_awaited_once_with()

    _patch_gw(monkeypatch, ctrl2, is_quota_exhausted=lambda _s: True)
    assert ctrl2.submit_toggle_random_ip(True, adapter=ctrl2.adapter).result() is False
    assert not ctrl2.adapter.enabled and ctrl2.adapter.messages[-1][0] == "quota_exhausted"

    _patch_gw(monkeypatch, ctrl2, sync_quota_snapshot=AsyncMock(side_effect=RuntimeError("down")))
    assert ctrl2.submit_toggle_random_ip(True, adapter=ctrl2.adapter).result() is False
    assert ctrl2.adapter.messages[-1][0] == "proxy_unavailable"
    assert ctrl2.submit_toggle_random_ip(False, adapter=ctrl2.adapter).result() is False
    assert not ctrl2.adapter.enabled


def test_account_connection_submission_and_startup_refresh(monkeypatch) -> None:
    ctrl = _FakeController()
    assert asyncio.run(ctrl._try_connect_random_ip_account_async(ctrl.adapter)) is True
    assert ctrl.adapter.messages == []

    fail = AsyncMock(side_effect=ProxyAuthenticationError("invalid_legacy_session"))
    _patch_gw(monkeypatch, ctrl, ensure_authenticated_session=fail)
    assert asyncio.run(ctrl._try_connect_random_ip_account_async(ctrl.adapter)) is False
    assert asyncio.run(ctrl._ensure_random_ip_ready_async(ctrl.adapter)) is False
    assert ctrl.adapter.open_quota_calls == 0

    _patch_gw(monkeypatch, ctrl, get_session_snapshot=lambda: {"authenticated": False})
    stop_signal = threading.Event()
    ctrl.handle_random_ip_submission(stop_signal=stop_signal, adapter=ctrl.adapter)
    ctrl.wait_random_ip_tasks()
    assert stop_signal.is_set() and not ctrl.adapter.enabled

    ctrl.adapter.enabled = True
    _patch_gw(monkeypatch, ctrl, get_session_snapshot=lambda: {"authenticated": True})
    ctrl.handle_random_ip_submission(stop_signal=threading.Event(), adapter=ctrl.adapter)
    ctrl.wait_random_ip_tasks()
    assert ctrl.adapter.counters

    connect = AsyncMock(return_value=SimpleNamespace(total_quota=5, used_quota=1))
    _patch_gw(monkeypatch, ctrl, ensure_authenticated_session=connect)
    ctrl.refresh_random_ip_counter(adapter=ctrl.adapter, ensure_account_session=True)
    ctrl.wait_random_ip_tasks()
    connect.assert_awaited_once()
