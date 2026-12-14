from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import time
from collections.abc import Callable, Coroutine, Mapping
from typing import TYPE_CHECKING

from software.application.errors import ProxyAuthenticationError
from software.application.ports import ProxyGatewayPort, RuntimeEnginePort
from software.logging.log_utils import log_deduped_message, reset_deduped_log_message

if TYPE_CHECKING:
    from software.application.run_service import _ProxyStateAdapter
    from software.application.run_state_store import RunStateStore

_RANDOM_IP_SYNC_FAILURE_LOG_KEY = "random_ip_quota_sync_failure"


class RandomIpRuntimeService:
    if TYPE_CHECKING:
        adapter: _ProxyStateAdapter
        _async_engine_client: RuntimeEnginePort
        _proxy_gateway: ProxyGatewayPort
        _random_ip_toggle_lock: threading.Lock
        _random_ip_toggle_active: bool
        _state_store: RunStateStore
        _random_ip_background_threads: set[threading.Thread]
        _random_ip_background_threads_lock: threading.Lock

        def sync_random_ip_enabled(self, enabled: bool) -> None: ...
        def notify_random_ip_loading(self, loading: bool, message: str = "") -> None: ...
        def _dispatch(self, callback: Callable[[], None]) -> None: ...

    def _mutate_background_threads[T](
        self, action: Callable[[set[threading.Thread]], T]
    ) -> T | None:
        lock = getattr(self, "_random_ip_background_threads_lock", None)
        threads = getattr(self, "_random_ip_background_threads", None)
        if lock is None or threads is None:
            return None
        with lock:
            return action(threads)

    def _track_random_ip_background_thread(self, thread: threading.Thread) -> None:
        self._mutate_background_threads(lambda s: s.add(thread))

    def _untrack_random_ip_background_thread(self, thread: threading.Thread) -> None:
        self._mutate_background_threads(lambda s: s.discard(thread))

    def collect_random_ip_background_threads(self) -> list[threading.Thread]:
        result = self._mutate_background_threads(list)
        return result if result is not None else []

    def _proxy_callbacks_active(self) -> bool:
        return not bool(getattr(self, "_closing", False))

    def _submit_random_ip_background_task[T](
        self, task_name: str, target: Callable[[], T]
    ) -> concurrent.futures.Future[T]:
        future: concurrent.futures.Future[T] = concurrent.futures.Future()

        def _runner() -> None:
            current = threading.current_thread()
            try:
                future.set_result(target())
            except Exception as exc:
                future.set_exception(exc)
            finally:
                self._untrack_random_ip_background_thread(current)

        thread = threading.Thread(target=_runner, daemon=True, name=f"RandomIpTask-{task_name}")
        self._track_random_ip_background_thread(thread)
        thread.start()
        return future

    def _resolve_counter_snapshot_values(
        self, snapshot: Mapping[str, float | bool]
    ) -> tuple[float, float]:
        total_value = snapshot.get("total_quota", 0.0)
        remaining_value = snapshot.get("remaining_quota", 0.0)
        if not isinstance(total_value, str | int | float):
            raise TypeError("total_quota 必须是数字")
        if not isinstance(remaining_value, str | int | float):
            raise TypeError("remaining_quota 必须是数字")
        total = max(0.0, float(total_value or 0.0))
        remaining = max(0.0, float(remaining_value or 0.0))
        return max(0.0, total - remaining), total

    def _call_adapter(
        self,
        adapter: _ProxyStateAdapter | None,
        error_label: str,
        callback: Callable[[_ProxyStateAdapter], None],
    ) -> None:
        if not self._proxy_callbacks_active() or not adapter:
            return
        try:
            callback(adapter)
        except Exception:
            logging.info(error_label, exc_info=True)

    def _show_random_ip_message(
        self,
        adapter: _ProxyStateAdapter | None,
        code: str,
        detail: str = "",
        *,
        level: str = "info",
    ) -> None:
        self._call_adapter(
            adapter, "显示随机IP提示失败", lambda a: a.notify(code, detail, level=level)
        )

    def _apply_random_ip_counter(
        self,
        adapter: _ProxyStateAdapter | None,
        *,
        used: float,
        total: float,
        custom_api: bool,
    ) -> None:
        self._call_adapter(
            adapter,
            "更新随机IP额度显示失败",
            lambda a: a.update_random_ip_counter(float(used), float(total), bool(custom_api)),
        )

    def _set_random_ip_enabled(self, adapter: _ProxyStateAdapter | None, enabled: bool) -> None:
        self._call_adapter(
            adapter, "更新随机IP开关失败", lambda a: a.set_random_ip_enabled(bool(enabled))
        )

    def _get_counter_snapshot(self) -> tuple[float, float, bool]:
        custom_api = bool(self._proxy_gateway.is_custom_api_active())
        if not custom_api and self._proxy_gateway.has_authenticated_session():
            try:
                return (
                    *self._resolve_counter_snapshot_values(
                        self._proxy_gateway.get_fresh_quota_snapshot()
                    ),
                    False,
                )
            except ProxyAuthenticationError as exc:
                if exc.detail.startswith("session_persist_failed"):
                    raise
                logging.warning("随机IP额度校验失败，回退本地快照：%s", exc.detail)
            except Exception as exc:
                logging.warning("读取随机IP额度失败，回退本地快照：%s", exc)
            return (
                *self._resolve_counter_snapshot_values(self._proxy_gateway.get_quota_snapshot()),
                False,
            )
        count, limit, local_custom_api = self._proxy_gateway.get_counter_snapshot_local()
        return (
            max(0.0, float(count or 0.0)),
            max(0.0, float(limit or 0.0)),
            bool(custom_api or local_custom_api),
        )

    def _refresh_random_ip_counter_now(
        self, adapter: _ProxyStateAdapter | None, *, ensure_account_session: bool = False
    ) -> None:
        if not adapter:
            return
        self._proxy_gateway.load_session_for_startup()
        if (
            ensure_account_session
            and not self._proxy_gateway.is_custom_api_active()
            and not self._proxy_gateway.has_authenticated_session()
        ):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                try:
                    asyncio.run(self._proxy_gateway.ensure_authenticated_session())
                except Exception as connection_error:
                    logging.info(
                        "随机IP账户自动连接失败：%s",
                        self._proxy_gateway.format_error(connection_error),
                    )
        try:
            used, total, custom_api = self._get_counter_snapshot()
        except ProxyAuthenticationError as exc:
            message = self._proxy_gateway.format_error(exc)
            logging.error("随机IP账号状态校验失败：%s", message)
            self._set_random_ip_enabled(adapter, False)
            self._show_random_ip_message(adapter, "proxy_auth_error", message, level="error")
            used, total, custom_api = self._get_counter_snapshot()
        except Exception as exc:
            logging.warning("刷新随机IP计数失败：%s", self._proxy_gateway.format_error(exc))
            used, total, custom_api = self._get_counter_snapshot()
        self._apply_random_ip_counter(adapter, used=used, total=total, custom_api=custom_api)

    async def _refresh_random_ip_counter_async(self, adapter: _ProxyStateAdapter | None) -> None:
        self._refresh_random_ip_counter_now(adapter)

    def _submit_random_ip_task[T](
        self, task_name: str, coro_factory: Callable[[], Coroutine[object, object, T]]
    ) -> concurrent.futures.Future[T]:
        if self._async_engine_client is None:
            raise RuntimeError("异步引擎未初始化")
        return self._async_engine_client.submit_ui_task(task_name, coro_factory)

    def refresh_random_ip_counter(
        self, *, adapter: _ProxyStateAdapter | None = None, ensure_account_session: bool = False
    ) -> None:
        resolved = adapter or getattr(self, "adapter", None)
        if not self._proxy_callbacks_active() or not resolved:
            return
        try:
            self._submit_random_ip_background_task(
                "refresh_random_ip_counter",
                lambda: self._refresh_random_ip_counter_now(
                    resolved, ensure_account_session=ensure_account_session
                ),
            )
        except Exception:
            logging.info("提交随机IP计数刷新任务失败", exc_info=True)

    async def _sync_random_ip_counter_from_server_task(
        self,
        *,
        adapter: _ProxyStateAdapter | None,
        silent: bool,
        min_interval_seconds: float,
    ) -> None:
        if not adapter or not self._begin_random_ip_server_sync(
            min_interval_seconds=min_interval_seconds
        ):
            return
        succeeded = False
        try:
            snapshot = await self._proxy_gateway.sync_quota_snapshot(emit_logs=not silent)
            used, total = self._resolve_counter_snapshot_values(snapshot)
            self._apply_random_ip_counter(adapter, used=used, total=total, custom_api=False)
            reset_deduped_log_message(_RANDOM_IP_SYNC_FAILURE_LOG_KEY)
            succeeded = True
        except Exception as exc:
            message = self._proxy_gateway.format_error(exc)
            log_deduped_message(
                _RANDOM_IP_SYNC_FAILURE_LOG_KEY,
                f"同步随机IP额度失败：{message}",
                level=logging.INFO if silent else logging.WARNING,
            )
            if not silent:
                self._show_random_ip_message(adapter, "proxy_sync_failed", message, level="warning")
            try:
                if (
                    isinstance(exc, ProxyAuthenticationError)
                    and exc.detail == "invalid_access_token"
                ):
                    used, total, custom_api = self._get_counter_snapshot()
                    self._apply_random_ip_counter(
                        adapter, used=used, total=total, custom_api=custom_api
                    )
                else:
                    self._refresh_random_ip_counter_now(adapter)
            except Exception:
                logging.info("同步失败后回退随机IP本地额度显示失败", exc_info=True)
        finally:
            self._finish_random_ip_server_sync(succeeded=succeeded)

    def _begin_random_ip_server_sync(self, *, min_interval_seconds: float = 0.0) -> bool:
        if (
            self._proxy_gateway.is_custom_api_active()
            or not self._proxy_gateway.has_authenticated_session()
        ):
            return False
        lock = getattr(self, "_random_ip_server_sync_lock", None)
        if lock is None:
            return True
        now = time.monotonic()
        with lock:
            if bool(getattr(self, "_random_ip_server_sync_active", False)):
                return False
            last_sync_at = float(getattr(self, "_random_ip_last_server_sync_at", 0.0) or 0.0)
            if min_interval_seconds > 0 and (now - last_sync_at) < float(min_interval_seconds):
                return False
            self._random_ip_server_sync_active = True
        return True

    def _finish_random_ip_server_sync(self, *, succeeded: bool) -> None:
        lock = getattr(self, "_random_ip_server_sync_lock", None)
        if lock is None:
            return
        with lock:
            if succeeded:
                self._random_ip_last_server_sync_at = time.monotonic()
            self._random_ip_server_sync_active = False

    def sync_random_ip_counter_from_server(
        self,
        *,
        adapter: _ProxyStateAdapter | None = None,
        silent: bool = True,
        min_interval_seconds: float = 0.0,
    ) -> None:
        resolved = adapter or getattr(self, "adapter", None)
        if not self._proxy_callbacks_active() or not resolved:
            return
        try:
            self._submit_random_ip_task(
                "sync_random_ip_counter_from_server",
                lambda: self._sync_random_ip_counter_from_server_task(
                    adapter=resolved, silent=silent, min_interval_seconds=min_interval_seconds
                ),
            )
        except Exception:
            logging.info("提交随机IP额度同步任务失败", exc_info=True)

    async def _try_connect_random_ip_account_async(
        self, adapter: _ProxyStateAdapter | None
    ) -> bool:
        try:
            session = await self._proxy_gateway.ensure_authenticated_session()
        except Exception as exc:
            message = (
                self._proxy_gateway.format_error(exc)
                if isinstance(exc, ProxyAuthenticationError)
                else str(exc)
            )
            self._show_random_ip_message(
                adapter, "account_connection_failed", message, level="error"
            )
            return False
        self._apply_random_ip_counter(
            adapter,
            used=max(0.0, float(session.used_quota or 0.0)),
            total=max(float(session.total_quota or 0.0), 0.0),
            custom_api=False,
        )
        return True

    async def _ensure_random_ip_ready_async(self, adapter: _ProxyStateAdapter | None) -> bool:
        if self._proxy_gateway.has_authenticated_session():
            return True
        self.notify_random_ip_loading(True, "connecting_account")
        return await self._try_connect_random_ip_account_async(adapter)

    async def _toggle_random_ip_async(
        self, enabled: bool, adapter: _ProxyStateAdapter | None
    ) -> bool:
        adapter = adapter or getattr(self, "adapter", None)
        enabled = bool(enabled)
        if not adapter:
            return enabled
        if not enabled:
            self._set_random_ip_enabled(adapter, False)
            return False
        if self._proxy_gateway.is_custom_api_active():
            self._set_random_ip_enabled(adapter, True)
            self._refresh_random_ip_counter_now(adapter)
            return True
        if not await self._ensure_random_ip_ready_async(adapter):
            self._set_random_ip_enabled(adapter, False)
            return False
        count, limit, _ = self._proxy_gateway.get_counter_snapshot_local()
        self._apply_random_ip_counter(
            adapter, used=float(count or 0.0), total=float(limit or 0.0), custom_api=False
        )
        try:
            self.notify_random_ip_loading(True, "syncing_quota")
            snapshot = await self._proxy_gateway.sync_quota_snapshot()
        except Exception as exc:
            self._show_random_ip_message(
                adapter,
                "proxy_unavailable",
                self._proxy_gateway.format_error(exc),
                level="warning",
            )
            self._set_random_ip_enabled(adapter, False)
            self._refresh_random_ip_counter_now(adapter)
            return False
        used_quota, total_quota = self._resolve_counter_snapshot_values(snapshot)
        self._apply_random_ip_counter(adapter, used=used_quota, total=total_quota, custom_api=False)
        if self._proxy_gateway.is_quota_exhausted({"authenticated": True, **snapshot}):
            self._show_random_ip_message(adapter, "quota_exhausted", "", level="warning")
            self._set_random_ip_enabled(adapter, False)
            return False
        self._set_random_ip_enabled(adapter, True)
        return True

    def submit_toggle_random_ip(
        self, enabled: bool, *, adapter: _ProxyStateAdapter | None = None
    ) -> concurrent.futures.Future[bool]:
        return self._submit_random_ip_task(
            "toggle_random_ip", lambda: self._toggle_random_ip_async(enabled, adapter)
        )

    async def _handle_random_ip_submission_async(
        self,
        *,
        stop_signal: threading.Event | None,
        adapter: _ProxyStateAdapter | None = None,
    ) -> None:
        adapter = adapter or getattr(self, "adapter", None)
        if not adapter or self._proxy_gateway.is_custom_api_active():
            return
        if not bool(self._proxy_gateway.get_session_snapshot().get("authenticated")):
            if stop_signal:
                stop_signal.set()
            self._set_random_ip_enabled(adapter, False)
            return
        await self._refresh_random_ip_counter_async(adapter)

    def handle_random_ip_submission(
        self,
        *,
        stop_signal: threading.Event | None,
        adapter: _ProxyStateAdapter | None = None,
    ) -> None:
        if not self._proxy_callbacks_active():
            return
        try:
            self._submit_random_ip_task(
                "handle_random_ip_submission",
                lambda: self._handle_random_ip_submission_async(
                    stop_signal=stop_signal, adapter=adapter
                ),
            )
        except Exception as exc:
            logging.warning("刷新随机IP状态失败：%s", self._proxy_gateway.format_error(exc))

    def request_toggle_random_ip(
        self, enabled: bool, *, on_done: Callable[[bool], None] | None = None
    ) -> bool:
        if not self._proxy_callbacks_active():
            return False
        with self._random_ip_toggle_lock:
            if self._random_ip_toggle_active:
                return False
            self._random_ip_toggle_active = True
        if enabled:
            self.notify_random_ip_loading(True, "processing")

        def _finish(final_enabled: bool) -> None:
            with self._random_ip_toggle_lock:
                self._random_ip_toggle_active = False
            if not self._proxy_callbacks_active():
                return
            self.sync_random_ip_enabled(bool(final_enabled))
            if enabled:
                self.notify_random_ip_loading(False, "")
            if callable(on_done):
                try:
                    on_done(bool(final_enabled))
                except Exception:
                    logging.info("随机IP异步回调执行失败", exc_info=True)
            self.refresh_random_ip_counter()

        try:
            future = self.submit_toggle_random_ip(bool(enabled))
        except Exception:
            logging.warning("随机IP异步切换提交失败", exc_info=True)
            with self._random_ip_toggle_lock:
                self._random_ip_toggle_active = False
            if enabled:
                self.notify_random_ip_loading(False, "")
            return False

        def _on_done_callback(done_future: concurrent.futures.Future[bool]) -> None:
            try:
                final_enabled = bool(done_future.result())
            except Exception:
                logging.warning("随机IP异步切换失败", exc_info=True)
                final_enabled = bool(
                    self._state_store.get_runtime_snapshot()
                    .get("settings", {})
                    .get("random_ip_enabled", False)
                )
            self._dispatch(lambda value=final_enabled: _finish(value))

        future.add_done_callback(_on_done_callback)
        return True
