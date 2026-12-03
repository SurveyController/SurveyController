from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

from software.application.errors import ProxyAuthenticationError
from software.application.run_parts.runtime_random_ip import (
    RandomIpRuntimeService,
)


class _FakeAdapter:
    def __init__(self) -> None:
        self.enabled = True
        self.messages: list[tuple[str, str, str]] = []
        self.counters: list[tuple[float, float, bool]] = []
        self.loading: list[tuple[bool, str]] = []
        self.open_quota_calls = 0

    def notify(self, code: str, detail: str = "", *, level: str = "info") -> None:
        self.messages.append((code, detail, level))

    def update_random_ip_counter(self, used: float, total: float, custom_api: bool) -> None:
        self.counters.append((used, total, custom_api))

    def set_random_ip_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def set_random_ip_loading(self, loading: bool, message: str = "") -> None:
        self.loading.append((bool(loading), str(message)))

    def request_quota(self):
        self.open_quota_calls += 1
        future = Future()
        future.set_result(True)
        return future


class _FakeController(RandomIpRuntimeService):
    def __init__(self) -> None:
        self.adapter = _FakeAdapter()
        self._proxy_gateway = SimpleNamespace(
            is_custom_api_active=lambda: False,
            has_authenticated_session=lambda: False,
            get_fresh_quota_snapshot=lambda: {
                "used_quota": 1,
                "remaining_quota": 4,
                "total_quota": 5,
            },
            get_quota_snapshot=lambda: {
                "used_quota": 1,
                "remaining_quota": 4,
                "total_quota": 5,
            },
            get_counter_snapshot_local=lambda: (1, 5, False),
            load_session_for_startup=lambda: None,
            sync_quota_snapshot=lambda **kwargs: asyncio.sleep(
                0, result={"used_quota": 1, "remaining_quota": 4, "total_quota": 5}
            ),
            ensure_authenticated_session=lambda: asyncio.sleep(
                0, result=SimpleNamespace(total_quota=5, used_quota=1)
            ),
            is_quota_exhausted=lambda snapshot: False,
            get_session_snapshot=lambda: {"authenticated": True},
            format_error=str,
        )
        self._async_engine_client = SimpleNamespace(submit_ui_task=self._submit_ui_task)
        self._random_ip_server_sync_lock = threading.Lock()
        self._random_ip_server_sync_active = False
        self._random_ip_last_server_sync_at = 0.0
        self._random_ip_background_threads: set[threading.Thread] = set()
        self._random_ip_background_threads_lock = threading.Lock()
        self._parent = None
        self.loading_events: list[tuple[bool, str]] = []
        self.refresh_calls: list[object] = []

    def _submit_ui_task(self, _task_name, coro_factory):
        future: Future[object] = Future()
        try:
            future.set_result(asyncio.run(coro_factory()))
        except Exception as exc:
            future.set_exception(exc)
        return future

    def notify_random_ip_loading(self, loading: bool, message: str = "") -> None:
        self.loading_events.append((bool(loading), str(message)))

    def refresh_random_ip_counter(self, *, adapter=None, ensure_account_session=False) -> None:
        self.refresh_calls.append(adapter)
        super().refresh_random_ip_counter(
            adapter=adapter,
            ensure_account_session=ensure_account_session,
        )

    def parent(self):
        return self._parent

    def wait_random_ip_tasks(self, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            if not self.collect_random_ip_background_threads():
                return
            time.sleep(0.01)
        raise AssertionError("随机IP后台任务未按时结束")


class RunControllerRandomIPTests:
    def test_invalid_access_token_does_not_trigger_automatic_reconnection(
        self, monkeypatch
    ) -> None:
        controller = _FakeController()
        monkeypatch.setattr(controller._proxy_gateway, "is_custom_api_active", lambda: False)
        monkeypatch.setattr(controller._proxy_gateway, "has_authenticated_session", lambda: True)

        async def invalid_token(**_kwargs):
            raise ProxyAuthenticationError("invalid_access_token")

        monkeypatch.setattr(controller._proxy_gateway, "sync_quota_snapshot", invalid_token)
        monkeypatch.setattr(
            controller._proxy_gateway,
            "ensure_authenticated_session",
            lambda: (_ for _ in ()).throw(AssertionError("sync must not reconnect")),
        )

        controller.sync_random_ip_counter_from_server(adapter=controller.adapter)
        controller.wait_random_ip_tasks()

        assert controller.adapter.counters[-1] == (1.0, 5.0, False)

    def test_submit_toggle_random_ip_covers_custom_api_success_quota_exhausted_and_failure(
        self, monkeypatch
    ) -> None:
        controller = _FakeController()

        monkeypatch.setattr(controller._proxy_gateway, "is_custom_api_active", lambda: True)
        assert controller.submit_toggle_random_ip(True, adapter=controller.adapter).result() is True
        assert controller.adapter.enabled is True
        assert controller.adapter.counters[-1][2] is True

        monkeypatch.setattr(controller._proxy_gateway, "is_custom_api_active", lambda: False)

        async def fake_ensure_random_ip_ready_async(_adapter):
            return True

        monkeypatch.setattr(
            controller, "_ensure_random_ip_ready_async", fake_ensure_random_ip_ready_async
        )
        monkeypatch.setattr(
            controller._proxy_gateway,
            "get_counter_snapshot_local",
            lambda: (1, 8, False),
        )

        async def fake_sync_quota_snapshot_from_server_async(*, emit_logs=True):
            assert emit_logs is True
            return {"used_quota": 2, "remaining_quota": 6, "total_quota": 8}

        monkeypatch.setattr(
            controller._proxy_gateway,
            "sync_quota_snapshot",
            fake_sync_quota_snapshot_from_server_async,
        )
        monkeypatch.setattr(controller._proxy_gateway, "is_quota_exhausted", lambda snapshot: False)
        assert controller.submit_toggle_random_ip(True, adapter=controller.adapter).result() is True
        assert controller.adapter.enabled is True
        assert controller.adapter.counters[-1] == (2.0, 8.0, False)

        monkeypatch.setattr(controller._proxy_gateway, "is_quota_exhausted", lambda snapshot: True)
        assert (
            controller.submit_toggle_random_ip(True, adapter=controller.adapter).result() is False
        )
        assert controller.adapter.enabled is False
        assert controller.adapter.messages[-1][0] == "quota_exhausted"

        async def fake_failed_sync_quota_snapshot_from_server_async(**_kwargs):
            raise RuntimeError("down")

        monkeypatch.setattr(
            controller._proxy_gateway,
            "sync_quota_snapshot",
            fake_failed_sync_quota_snapshot_from_server_async,
        )
        assert (
            controller.submit_toggle_random_ip(True, adapter=controller.adapter).result() is False
        )
        assert controller.adapter.messages[-1][0] == "proxy_unavailable"

        assert (
            controller.submit_toggle_random_ip(False, adapter=controller.adapter).result() is False
        )
        assert controller.adapter.enabled is False

    def test_account_connection_and_submission_path_are_async_only(self, monkeypatch) -> None:
        controller = _FakeController()

        monkeypatch.setattr(
            controller._proxy_gateway,
            "ensure_authenticated_session",
            lambda: asyncio.sleep(0, result=SimpleNamespace(total_quota=5, used_quota=1)),
        )
        ok = asyncio.run(controller._try_connect_random_ip_account_async(controller.adapter))
        assert ok is True
        assert controller.adapter.messages == []

        async def failed_connection():
            raise ProxyAuthenticationError("invalid_legacy_session")

        monkeypatch.setattr(
            controller._proxy_gateway,
            "ensure_authenticated_session",
            failed_connection,
        )
        ok = asyncio.run(controller._try_connect_random_ip_account_async(controller.adapter))
        assert ok is False

        monkeypatch.setattr(controller._proxy_gateway, "has_authenticated_session", lambda: False)
        monkeypatch.setattr(
            controller._proxy_gateway, "ensure_authenticated_session", failed_connection
        )
        assert asyncio.run(controller._ensure_random_ip_ready_async(controller.adapter)) is False
        assert controller.adapter.open_quota_calls == 0

        monkeypatch.setattr(controller._proxy_gateway, "is_custom_api_active", lambda: False)
        monkeypatch.setattr(
            controller._proxy_gateway, "get_session_snapshot", lambda: {"authenticated": False}
        )
        stop_signal = threading.Event()
        controller.handle_random_ip_submission(stop_signal=stop_signal, adapter=controller.adapter)
        controller.wait_random_ip_tasks()
        assert stop_signal.is_set()
        assert controller.adapter.enabled is False

        controller.adapter.enabled = True
        monkeypatch.setattr(
            controller._proxy_gateway, "get_session_snapshot", lambda: {"authenticated": True}
        )
        controller.handle_random_ip_submission(
            stop_signal=threading.Event(), adapter=controller.adapter
        )
        controller.wait_random_ip_tasks()
        assert controller.adapter.counters

    def test_startup_refresh_can_connect_legacy_account(self, monkeypatch) -> None:
        controller = _FakeController()
        connected = []
        monkeypatch.setattr(controller._proxy_gateway, "is_custom_api_active", lambda: False)
        monkeypatch.setattr(controller._proxy_gateway, "has_authenticated_session", lambda: False)

        async def connect():
            connected.append(True)
            return SimpleNamespace(total_quota=5, used_quota=1)

        monkeypatch.setattr(controller._proxy_gateway, "ensure_authenticated_session", connect)
        controller.refresh_random_ip_counter(
            adapter=controller.adapter,
            ensure_account_session=True,
        )
        controller.wait_random_ip_tasks()

        assert connected == [True]
