from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from software.application.run_service import RunApplicationService


def collect_unique_threads(candidates: Iterable[Any]) -> list[threading.Thread]:
    seen: set[int] = set()
    threads: list[threading.Thread] = []
    for candidate in candidates:
        if not isinstance(candidate, threading.Thread):
            continue
        identifier = id(candidate)
        if identifier in seen:
            continue
        seen.add(identifier)
        threads.append(candidate)
    return threads


def clear_finished_thread(value: threading.Thread | None) -> threading.Thread | None:
    if value is not None and not value.is_alive():
        return None
    return value


def request_shutdown_for_close(
    service: RunApplicationService, timeout_seconds: float = 5.0
) -> None:
    service._closing = True
    service._interactions.cancel_pending()
    with service._close_shutdown_lock:
        active = service._close_shutdown_thread
        if isinstance(active, threading.Thread) and active.is_alive():
            return

        def _worker() -> None:
            try:
                service._close_shutdown_result = bool(
                    service.shutdown_for_close(timeout_seconds=timeout_seconds)
                )
            except Exception:
                service._close_shutdown_result = False
                logging.warning("异步关闭收尾失败", exc_info=True)
            finally:
                with service._close_shutdown_lock:
                    if service._close_shutdown_thread is threading.current_thread():
                        service._close_shutdown_thread = None

        thread = threading.Thread(
            target=_worker,
            daemon=True,
            name="CloseShutdownWorker",
        )
        service._close_shutdown_thread = thread
        service._close_shutdown_result = False
        thread.start()


def wait_for_shutdown(service: RunApplicationService, timeout_seconds: float = 5.0) -> bool:
    with service._close_shutdown_lock:
        thread = service._close_shutdown_thread
        if thread is None:
            return service._close_shutdown_result
    if thread is threading.current_thread():
        return False
    thread.join(timeout=max(0.0, timeout_seconds))
    return not thread.is_alive() and service._close_shutdown_result


def collect_shutdown_threads(service: RunApplicationService) -> list[threading.Thread]:
    engine_thread = service._async_engine_client.thread
    return collect_unique_threads(
        [
            service._init_gate_thread,
            *(thread for thread in service.worker_threads if thread is not engine_thread),
            service._monitor_thread,
            service._status_snapshot_monitor_thread,
            *service.collect_random_ip_background_threads(),
        ]
    )


def shutdown_for_close(service: RunApplicationService, timeout_seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout_seconds or 0.0))
    service._closing = True
    service._interactions.cancel_pending()
    service.stop_run()

    current = threading.current_thread()
    pending = [thread for thread in collect_shutdown_threads(service) if thread is not current]

    engine_stopped = False
    try:
        remaining = max(0.0, deadline - time.monotonic())
        service._async_engine_client.shutdown(timeout=remaining)
        engine_thread = service._async_engine_client.thread
        engine_stopped = engine_thread is None or not engine_thread.is_alive()
    except Exception:
        logging.warning("关闭窗口时停止 async-first 内核失败", exc_info=True)

    while True:
        alive = [thread for thread in pending if thread.is_alive()]
        if not alive:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        for thread in alive:
            thread.join(timeout=max(0.0, min(0.1, deadline - time.monotonic())))

    service.worker_threads = [thread for thread in service.worker_threads if thread.is_alive()]
    service._monitor_thread = clear_finished_thread(service._monitor_thread)
    service._init_gate_thread = clear_finished_thread(service._init_gate_thread)
    alive = [thread for thread in pending if thread.is_alive()]
    if alive:
        logging.warning(
            "关闭窗口时仍有后台线程未退出：%s",
            ", ".join(thread.name or "UnnamedThread" for thread in alive),
        )
    return engine_stopped and not alive
