from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from software.ui.workers.ai_test_worker import ai_test_result
from software.ui.workers.update_worker import UpdateCheckWorker


@pytest.mark.parametrize(
    ("check_fn", "interrupted", "expected"),
    [
        (
            lambda: {"has_update": True, "status": "ok", "version": "1.2.3"},
            False,
            [(True, {"has_update": True, "status": "ok", "version": "1.2.3"})],
        ),
        (lambda: None, False, [(False, {"has_update": False, "status": "unknown"})]),
        (
            lambda: (_ for _ in ()).throw(RuntimeError("network down")),
            False,
            [(False, {"has_update": False, "status": "unknown"})],
        ),
        (lambda: {"has_update": True, "status": "ok", "version": "1.2.3"}, True, []),
    ],
)
def test_update_check_worker_emits_expected_results(
    monkeypatch, check_fn, interrupted: bool, expected: list
) -> None:
    worker, received = UpdateCheckWorker(), []
    worker.finished.connect(lambda has_update, payload: received.append((has_update, payload)))
    fake_mod = SimpleNamespace(UpdateManager=SimpleNamespace(check_updates=check_fn))
    monkeypatch.setitem(sys.modules, "software.update.updater", fake_mod)
    if interrupted:
        monkeypatch.setattr(
            worker, "thread", lambda: SimpleNamespace(isInterruptionRequested=lambda: True)
        )
    worker.run()
    assert received == expected


def test_ai_test_result_formats_success_failure_and_exception() -> None:
    assert ai_test_result("连接成功：延迟 120ms") == (True, "连接成功：延迟 120ms")
    assert ai_test_result("服务暂时不可用") == (False, "服务暂时不可用")
    assert ai_test_result(error=RuntimeError("timeout")) == (False, "连接失败: timeout")
