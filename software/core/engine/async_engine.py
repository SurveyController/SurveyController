from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import time
from collections.abc import Callable, Coroutine, Sequence
from typing import TypeVar

from surveycore.core.engine.async_events import AsyncRunContext
from surveycore.core.engine.async_scheduler import AsyncScheduler
from surveycore.core.engine.async_status_bus import AsyncStatusBus

from software.core.engine.async_http_submitter import AsyncHttpSubmitter
from software.core.engine.async_runtime_loop import AsyncSlotRunner
from software.core.engine.engine_state import EngineState, validate_engine_state_transition
from software.core.engine.runtime_control_port import RuntimeControlPort
from software.core.engine.task_registry import TaskRegistry
from software.core.task import ExecutionConfig, ExecutionState
from software.network.http.async_client import aclose_for_loop, async_client_scope
from software.network.http.client import close as close_sync_http_clients
from software.providers.contracts import ProviderParseResult
from software.providers.registry import parse_survey

_ResultT = TypeVar("_ResultT")
_PROXY_SOURCE_LABELS = {"default": "默认", "benefit": "限时福利", "custom": "自定义"}


def _format_seconds_range(value: object) -> str:
    if not isinstance(value, Sequence) or isinstance(value, str) or len(value) != 2:
        return "未知"
    try:
        start, end = value
        return f"{int(start)}-{int(end)}秒"
    except Exception:
        return "未知"


def _format_proxy_source(source: object) -> str:
    normalized = str(source or "default").strip().lower()
    return _PROXY_SOURCE_LABELS.get(normalized, normalized or "默认")


class AsyncRuntimeEngine:
    def __init__(self, *, status_bus: AsyncStatusBus | None = None, app_version: str = "") -> None:
        self._status_bus = status_bus or AsyncStatusBus()
        self._app_version = str(app_version or "")
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_ready = threading.Event()
        self._start_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._run_future: concurrent.futures.Future[None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._pause_event: asyncio.Event | None = None
        self._pause_requested = False
        self._engine_state = EngineState.OPEN
        self._ui_task_registry: TaskRegistry | None = None
        self._state: ExecutionState | None = None
        self._loop_start_error: BaseException | None = None

    @property
    def thread(self) -> threading.Thread | None:
        return self._thread

    @property
    def engine_state(self) -> EngineState:
        with self._lifecycle_lock:
            return self._engine_state

    def _set_engine_state_locked(self, target: EngineState) -> None:
        self._engine_state = validate_engine_state_transition(self._engine_state, target)

    def _signal_loop(self, callback: Callable[[], None], label: str) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(callback)
            except RuntimeError:
                logging.debug("AsyncRuntimeEngine loop 已关闭，忽略 %s 信号", label, exc_info=True)

    def _teardown_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                _, pending = loop.run_until_complete(asyncio.wait(pending, timeout=1.0))
            if pending:
                logging.warning(
                    "事件循环关闭后仍有任务未退出：%s",
                    ", ".join(sorted(task.get_name() for task in pending)),
                )
        except Exception:
            logging.warning("取消事件循环后台任务失败", exc_info=True)
        for label, coro_fn in (
            ("关闭事件循环异步生成器失败", loop.shutdown_asyncgens),
            ("回收事件循环 HTTP 客户端失败", lambda: aclose_for_loop(loop)),
        ):
            try:
                loop.run_until_complete(coro_fn())
            except Exception:
                logging.warning(label, exc_info=True)
        try:
            loop.close()
        finally:
            self._mark_stopped(loop)

    def start(self) -> None:
        wait_for_existing_loop = False
        with self._start_lock:
            with self._lifecycle_lock:
                if self._engine_state is EngineState.RUNNING:
                    if self._thread is None or not self._thread.is_alive():
                        raise RuntimeError("AsyncRuntimeEngine 运行线程已退出")
                    wait_for_existing_loop = True
                elif self._engine_state is not EngineState.OPEN:
                    raise RuntimeError(
                        f"AsyncRuntimeEngine 已关闭或正在关闭：{self._engine_state.value}"
                    )
                elif self._thread is not None and self._thread.is_alive():
                    return

            if wait_for_existing_loop:
                self._loop_ready.wait()
                if self._loop_start_error is not None:
                    raise RuntimeError(
                        "AsyncRuntimeEngine loop 启动失败"
                    ) from self._loop_start_error
                return

            self._loop_ready.clear()
            self._loop_start_error = None

            def _runner() -> None:
                loop: asyncio.AbstractEventLoop | None = None
                try:
                    loop = asyncio.new_event_loop()
                    self._loop = loop
                    asyncio.set_event_loop(loop)
                    self._ui_task_registry = TaskRegistry()
                    self._loop_ready.set()
                    loop.run_forever()
                except BaseException as exc:
                    self._loop_start_error = exc
                    logging.exception("AsyncRuntimeEngine loop 启动失败")
                finally:
                    self._loop_ready.set()
                    if loop is not None:
                        self._teardown_loop(loop)
                    else:
                        with self._lifecycle_lock:
                            self._thread = None
                            self._set_engine_state_locked(EngineState.OPEN)

            thread = threading.Thread(target=_runner, daemon=True, name="AsyncRuntimeEngine")
            with self._lifecycle_lock:
                self._thread = thread
                self._set_engine_state_locked(EngineState.RUNNING)
            try:
                thread.start()
            except Exception:
                with self._lifecycle_lock:
                    if self._thread is thread:
                        self._thread = None
                        self._set_engine_state_locked(EngineState.OPEN)
                raise
        self._loop_ready.wait()
        if self._loop_start_error is not None:
            raise RuntimeError("AsyncRuntimeEngine loop 启动失败") from self._loop_start_error

    def _mark_stopped(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        with self._lifecycle_lock:
            if loop is None or self._loop is loop or self._thread is threading.current_thread():
                self._loop = None
                self._thread = None
                self._set_engine_state_locked(EngineState.CLOSED)

    def _submit(
        self, coro: Coroutine[object, object, _ResultT]
    ) -> concurrent.futures.Future[_ResultT]:
        try:
            self.start()
            with self._lifecycle_lock:
                if self._engine_state is not EngineState.RUNNING:
                    raise RuntimeError(
                        f"AsyncRuntimeEngine 不接受新任务：{self._engine_state.value}"
                    )
                loop = self._loop
                if loop is None or loop.is_closed():
                    raise RuntimeError("AsyncRuntimeEngine loop 未启动")
                return asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception:
            if callable(close := getattr(coro, "close", None)):
                close()
            raise

    def start_run(
        self,
        *,
        config: ExecutionConfig,
        state: ExecutionState,
        runtime_bridge: RuntimeControlPort | None = None,
    ) -> concurrent.futures.Future[None]:
        with self._run_lock:
            if self._run_future is not None and not self._run_future.done():
                raise RuntimeError("任务已在运行中")
            state.stop_event.clear()
            self._state = state
            self._pause_requested = False
            try:
                future = self._submit(
                    self._run(config=config, state=state, runtime_bridge=runtime_bridge)
                )
            except Exception:
                self._state = None
                raise
            self._run_future = future
            return future

    async def _run(
        self,
        *,
        config: ExecutionConfig,
        state: ExecutionState,
        runtime_bridge: RuntimeControlPort | None = None,
    ) -> None:
        with self._run_lock:
            self._stop_event = asyncio.Event()
            self._pause_event = asyncio.Event()
            self._state = state
            state.proxy_fetch_async_lock = asyncio.Lock()
            if state.stop_event.is_set():
                self._stop_event.set()
            if self._pause_requested:
                self._pause_event.set()
        worker_count = max(1, int(config.num_threads or 1))
        state.ensure_worker_threads(worker_count, prefix="Slot")
        active_slot_count = (
            min(worker_count, max(1, config.target_num - state.cur_num))
            if config.target_num > 0
            else worker_count
        )
        scheduler = AsyncScheduler(concurrency=active_slot_count)
        run_context = AsyncRunContext(
            state=state,
            stop_event=self._stop_event,
            pause_event=self._pause_event,
            status_sink=self._status_bus.emit,
        )
        logging.info(
            "任务启动：版本=%s 问卷链接=%s 平台=%s 目标份数=%s 当前进度=%s/%s 并发数=%s 作答时长=%s 随机IP=%s 代理源=%s 运行时=纯HTTP",
            self._app_version,
            config.url or "",
            config.survey_provider or "",
            config.target_num,
            state.cur_num,
            config.target_num,
            worker_count,
            _format_seconds_range(config.answer_duration_range_seconds),
            "开启" if config.random_proxy_ip_enabled else "关闭",
            _format_proxy_source(config.proxy_source),
        )
        try:
            async with async_client_scope():
                precomputed_block_reason = AsyncHttpSubmitter(
                    config=config, state=state, slot_label="Slot-1"
                ).resolve_block_reason()
                try:
                    async with asyncio.TaskGroup() as task_group:
                        for slot_index in range(active_slot_count):
                            task_group.create_task(
                                AsyncSlotRunner(
                                    slot_id=slot_index + 1,
                                    config=config,
                                    state=state,
                                    run_context=run_context,
                                    scheduler=scheduler,
                                    runtime_bridge=runtime_bridge,
                                    precomputed_block_reason=precomputed_block_reason,
                                ).run(),
                                name=f"AsyncSlotRunner-{slot_index + 1}",
                            )
                except* Exception as exc_group:
                    errors = [
                        exc
                        for exc in exc_group.exceptions
                        if not isinstance(exc, asyncio.CancelledError)
                    ]
                    if not errors:
                        raise
                    if len(errors) == 1:
                        raise errors[0] from None
                    raise ExceptionGroup("AsyncRuntimeEngine slot 运行失败", errors) from None
                finally:
                    if self._stop_event is not None:
                        self._stop_event.set()
                    await scheduler.close()
        finally:
            if self._stop_event is not None:
                self._stop_event.set()
            state.stop_event.set()
            with self._run_lock:
                self._stop_event = None
                self._pause_event = None
                self._pause_requested = False
                self._state = None

    def stop_run(self) -> None:
        with self._run_lock:
            stop_event = self._stop_event
            if self._state is not None:
                self._state.stop_event.set()
            if self._run_future is not None and self._run_future.done():
                self._run_future = None
        if stop_event is not None:
            self._signal_loop(stop_event.set, "stop")

    def pause_run(self, reason: str = "") -> None:
        del reason
        with self._run_lock:
            self._pause_requested = True
            pause_event = self._pause_event
        if pause_event is not None:
            self._signal_loop(pause_event.set, "pause")

    def resume_run(self) -> None:
        with self._run_lock:
            self._pause_requested = False
            pause_event = self._pause_event
        if pause_event is not None:
            self._signal_loop(pause_event.clear, "resume")

    def parse_survey(self, url: str) -> concurrent.futures.Future[ProviderParseResult]:
        return self._submit(parse_survey(url))

    def submit_ui_task[T](
        self, task_name: str, coro_factory: Callable[[], Coroutine[object, object, T]]
    ) -> concurrent.futures.Future[T]:
        async def _run_task() -> T:
            logging.debug("AsyncUiTaskService 执行任务：%s", task_name)
            if self._ui_task_registry is None:
                raise RuntimeError("AsyncRuntimeEngine 后台任务注册表未初始化")
            return await self._ui_task_registry.create_task(coro_factory(), name=task_name)

        return self._submit(_run_task())

    def shutdown(self, *, timeout: float = 5.0) -> None:
        timeout_seconds = max(0.0, float(timeout or 0.0))
        deadline = time.monotonic() + timeout_seconds
        with self._start_lock, self._lifecycle_lock:
            if self._engine_state is EngineState.CLOSED:
                return
            self._set_engine_state_locked(EngineState.STOPPING)
            thread, loop, future = self._thread, self._loop, self._run_future
        if loop is None and thread is not None:
            self._loop_ready.wait(timeout=max(0.0, deadline - time.monotonic()))
            with self._lifecycle_lock:
                loop = self._loop
        self.stop_run()
        called_from_engine_thread = thread is threading.current_thread()
        if future is not None and not called_from_engine_thread:
            try:
                future.result(timeout=max(0.0, deadline - time.monotonic()))
            except Exception:
                logging.debug("AsyncRuntimeEngine shutdown 等待运行结束失败", exc_info=True)
        if loop is not None and not loop.is_closed():
            if self._ui_task_registry is not None and not called_from_engine_thread:
                try:
                    asyncio.run_coroutine_threadsafe(
                        self._ui_task_registry.drain(grace_seconds=1.0), loop
                    ).result(timeout=max(0.0, deadline - time.monotonic()))
                except Exception:
                    logging.warning("等待后台 UI 任务收尾失败", exc_info=True)
            self._signal_loop(loop.stop, "stop")
        if thread is not None and not called_from_engine_thread and thread.is_alive():
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if thread is None or not thread.is_alive():
            self._mark_stopped(loop)
            close_sync_http_clients()
        else:
            logging.warning("AsyncRuntimeEngine 在 %.1f 秒关闭期限内未退出", timeout_seconds)


class AsyncEngineClient:
    def __init__(self, engine: AsyncRuntimeEngine | None = None) -> None:
        self._engine = engine or AsyncRuntimeEngine()

    @property
    def thread(self) -> threading.Thread | None:
        return self._engine.thread

    @property
    def engine_state(self) -> EngineState:
        return self._engine.engine_state

    def start_run(
        self,
        config: ExecutionConfig,
        state: ExecutionState,
        *,
        runtime_bridge: RuntimeControlPort | None = None,
    ) -> concurrent.futures.Future[None]:
        return self._engine.start_run(config=config, state=state, runtime_bridge=runtime_bridge)

    def stop_run(self) -> None:
        self._engine.stop_run()

    def pause_run(self, reason: str = "") -> None:
        self._engine.pause_run(reason)

    def resume_run(self) -> None:
        self._engine.resume_run()

    def parse_survey(self, url: str) -> concurrent.futures.Future[ProviderParseResult]:
        return self._engine.parse_survey(url)

    def submit_ui_task[T](
        self, task_name: str, coro_factory: Callable[[], Coroutine[object, object, T]]
    ) -> concurrent.futures.Future[T]:
        return self._engine.submit_ui_task(task_name, coro_factory)

    def shutdown(self, *, timeout: float = 5.0) -> None:
        self._engine.shutdown(timeout=timeout)


__all__ = ["AsyncEngineClient", "AsyncRuntimeEngine", "EngineState"]
