from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from software.logging.log_utils import AsyncFileHandler, LogBufferHandler


def _record(name: str, message: str) -> logging.LogRecord:
    return logging.LogRecord(name, logging.INFO, __file__, 10, message, (), None)


def _wait_until(predicate, timeout: float = 1.5) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def make_handler():
    handlers: list[LogBufferHandler] = []

    def _create(capacity: int = 10) -> LogBufferHandler:
        h = LogBufferHandler(capacity=capacity)
        handlers.append(h)
        return h

    yield _create
    for h in handlers:
        h.stop()


def test_emit_keeps_only_latest_records_when_capacity_is_reached(make_handler) -> None:
    handler = make_handler(capacity=2)
    for msg in ("第一条", "第二条", "第三条"):
        handler.emit(_record("unit.logbuffer.capacity", msg))
    assert _wait_until(lambda: len(handler.get_records()) == 2)
    texts = [e.text for e in handler.get_records()]
    assert (
        not any("第一条" in t for t in texts)
        and any("第二条" in t for t in texts)
        and any("第三条" in t for t in texts)
    )


def test_emit_filters_sensitive_and_noise_messages(make_handler) -> None:
    handler = make_handler()
    handler.emit(_record("unit.logbuffer.filter", "Authorization: Bearer abc"))
    handler.emit(_record("unit.logbuffer.filter", "QFluentWidgets Pro is now released"))
    time.sleep(0.15)
    assert handler.get_records() == []


def test_worker_survives_process_record_failure_and_handles_next_log(make_handler) -> None:
    handler = make_handler()
    orig_format = handler.format
    with (
        patch("software.logging.log_utils._safe_internal_log") as mock_safe_log,
        patch.object(
            handler,
            "format",
            side_effect=[
                RuntimeError("boom"),
                orig_format(_record("unit.logbuffer.failure", "恢复后的日志")),
            ],
        ),
    ):
        handler.emit(_record("unit.logbuffer.failure", "坏日志"))
        handler.emit(_record("unit.logbuffer.failure", "好日志"))
        assert _wait_until(lambda: any("恢复后的日志" in e.text for e in handler.get_records()))
    assert handler._worker_thread is not None and handler._worker_thread.is_alive()
    mock_safe_log.assert_called()


def test_emit_is_safe_under_multiple_threads(make_handler) -> None:
    handler, barrier = make_handler(capacity=20), threading.Barrier(5)

    def _worker(idx: int) -> None:
        barrier.wait()
        handler.emit(_record("unit.logbuffer.concurrent", f"日志-{idx}"))

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=1.0)
    assert _wait_until(lambda: len(handler.get_records()) == 5)
    texts = [e.text for e in handler.get_records()]
    assert all(any(f"日志-{i}" in t for t in texts) for i in range(5))


def test_async_file_handler_writes_without_calling_file_handler_emit(tmp_path: Path) -> None:
    path = tmp_path / "session.log"
    handler = AsyncFileHandler(str(path))
    handler.setFormatter(logging.Formatter("%(message)s"))
    try:
        handler.emit(_record("unit.logfile.async", "异步落盘"))
        handler.flush()
        assert _wait_until(lambda: path.exists() and "异步落盘" in path.read_text(encoding="utf-8"))
    finally:
        handler.close()
