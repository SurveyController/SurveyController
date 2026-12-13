from unittest.mock import Mock

import pytest

from software.application.run_state_store import RunStateStore
from software.application.scheduled_submit_service import ScheduledSubmitService


def _service(store, dispatch):
    return ScheduledSubmitService(
        async_engine_client=Mock(),
        state_store=store,
        start_run_callback=Mock(),
        emit_event=Mock(),
        dispatch_async=dispatch,
    )


def test_failed_dispatch_applies_status_once():
    store = RunStateStore()
    service = _service(store, Mock(side_effect=RuntimeError("派发失败")))
    service._dispatch_runtime_patch({"phase": "scheduled_waiting"})
    assert store.get_runtime_snapshot()["phase"] == "scheduled_waiting"


def test_exception_in_dispatched_callback_does_not_repeat_it():
    store = Mock(spec=RunStateStore)
    store.apply_runtime_patch.side_effect = RuntimeError("更新失败")
    service = _service(store, lambda callback: callback())
    patch = {"phase": "scheduled_waiting"}
    with pytest.raises(RuntimeError, match="更新失败"):
        service._dispatch_runtime_patch(patch)
    store.apply_runtime_patch.assert_called_once_with(patch)
