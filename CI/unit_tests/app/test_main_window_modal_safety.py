from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QThread
from PySide6.QtGui import QIcon

import software.io.config.store as config_store
import software.ui.shell.main_window_parts.dialogs as dialogs_mod
import software.ui.shell.main_window_parts.lifecycle as lifecycle_mod
from CI.unit_tests.app._helpers import FakeMessageBox, FakeSignal
from software.ui.shell.main_window_parts.dialogs import MainWindowDialogsMixin
from software.ui.shell.main_window_parts.lifecycle import MainWindowLifecycleMixin


class _FakeDialogsWindow(MainWindowDialogsMixin):
    def __init__(self) -> None:
        self._async_dialog_refs: list[FakeMessageBox] = []
        self.destroyed = FakeSignal()
        self._task_result_tray_icon = None

    def thread(self) -> QThread:
        return QThread.currentThread()

    def isVisible(self) -> bool:
        return True

    def isMinimized(self) -> bool:
        return False

    def window(self) -> None:
        return None

    def windowIcon(self) -> QIcon:
        return QIcon()


class _FakeLifecycleWindow(MainWindowLifecycleMixin):
    def __init__(self) -> None:
        self._close_request_pending = self._close_request_confirmed = self._is_closing = False
        self._skip_save_on_close = False
        self.close_called = 0
        self.confirm_result = self.saved_via_dialog = True
        self.saved_cfg = None
        self.cleanup_events: list[str] = []
        rec = self.cleanup_events.append
        self._random_ip_quota_auto_sync_timer = SimpleNamespace(stop=lambda: rec("quota_timer"))
        self._boot_splash = SimpleNamespace(cleanup=lambda: rec("boot_splash"))
        self._quota_redeem_dialog = SimpleNamespace(close=lambda: rec("quota_dialog"))
        self._async_dialog_refs = [
            SimpleNamespace(close=lambda n=n: rec(n)) for n in ("async1", "async2")
        ]
        self.controller = SimpleNamespace(
            request_shutdown_for_close=lambda: rec("shutdown"),
            running=False,
            _starting=False,
            stop_run=lambda: rec("stop_run"),
        )
        self.dashboard = SimpleNamespace(
            _is_closing=False, execution_panel=SimpleNamespace(cleanup=lambda: rec("log_timer"))
        )

    def _stop_update_check_worker(self) -> None:
        return None

    def _cancel_startup_update_check(self) -> None:
        return None

    def close(self) -> bool:
        self.close_called += 1
        return True

    def _confirm_close_with_optional_save(self) -> bool:
        return self.confirm_result

    def _collect_current_config_snapshot(self):
        self.saved_cfg = "snapshot"
        return self.saved_cfg

    def _save_config_via_dialog(self, cfg) -> bool:
        self.saved_cfg = cfg
        return self.saved_via_dialog


def test_async_dialog_message_boxes_and_parent_destruction(monkeypatch) -> None:
    FakeMessageBox.instances.clear()
    window, logs = _FakeDialogsWindow(), []
    monkeypatch.setattr(dialogs_mod, "MessageBox", FakeMessageBox)
    monkeypatch.setattr(dialogs_mod, "log_action", lambda *a, **kw: logs.append((a, kw)))
    monkeypatch.setattr(window, "_dispatch_to_ui_async", lambda func: func())

    accepted = window.request_confirm_dialog("确认", "继续吗")
    box = FakeMessageBox.instances[-1]
    assert box.opened is True and accepted.done() is False
    box.finished.emit(1)
    assert accepted.result() is True

    message = window.show_message_dialog("消息", "已打开")
    FakeMessageBox.instances[-1].finished.emit(0)
    assert message.result() is False and len(logs) == 4 and len(window._async_dialog_refs) == 2
    for b in list(FakeMessageBox.instances):
        b.destroyed.emit()
    assert window._async_dialog_refs == []

    pending = window.request_confirm_dialog("确认", "继续吗")
    assert not pending.done()
    window.destroyed.emit()
    assert pending.result() is False


@pytest.mark.parametrize(("confirm", "expected_close"), [(True, 1), (False, 0)])
def test_schedule_deferred_close_confirmation(
    monkeypatch, confirm: bool, expected_close: int
) -> None:
    window = _FakeLifecycleWindow()
    window.confirm_result = confirm
    monkeypatch.setattr(lifecycle_mod.QTimer, "singleShot", lambda _ms, _recv, fn: fn())
    window._schedule_deferred_close_confirmation()
    assert not window._close_request_pending and window._close_request_confirmed is confirm
    assert window.close_called == expected_close


def test_cleanup_and_save_close_confirmation_paths(monkeypatch) -> None:
    window = _FakeLifecycleWindow()
    MainWindowLifecycleMixin._cleanup_runtime_resources_on_close(window)
    assert window._is_closing and window.dashboard._is_closing
    assert window.cleanup_events == [
        "quota_timer",
        "shutdown",
        "boot_splash",
        "log_timer",
        "quota_dialog",
        "async1",
        "async2",
    ]

    FakeMessageBox.instances.clear()
    saved_calls: list = []
    for attr, val in (
        ("get_user_config_directory", lambda: "D:/configs"),
        ("MessageBox", FakeMessageBox),
        ("PushButton", lambda text, _p=None: SimpleNamespace(text=str(text), clicked=FakeSignal())),
        ("app_settings", lambda: SimpleNamespace(value=lambda _k: True)),
        ("get_bool_from_qsettings", lambda *_a, **_kw: True),
    ):
        monkeypatch.setattr(lifecycle_mod, attr, val)
    monkeypatch.setattr(lifecycle_mod.os, "makedirs", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        config_store, "save_config", lambda cfg, path, **kw: saved_calls.append((cfg, path, kw))
    )

    monkeypatch.setattr(
        lifecycle_mod.QFileDialog, "getSaveFileName", lambda *_a, **_kw: ("D:/cfg.json", "json")
    )
    assert MainWindowLifecycleMixin._save_config_via_dialog(window, "cfg") is True
    assert saved_calls == [("cfg", "D:/cfg.json", {"include_secrets": True})]

    monkeypatch.setattr(
        lifecycle_mod.QFileDialog, "getSaveFileName", lambda *_a, **_kw: ("", "json")
    )
    for exec_res in (False, True):
        FakeMessageBox.next_exec_result = exec_res
        assert MainWindowLifecycleMixin._save_config_via_dialog(window, "cfg") is exec_res

    FakeMessageBox.next_exec_result = 0
    assert MainWindowLifecycleMixin._confirm_close_with_optional_save(window) is False

    FakeMessageBox.next_exec_result = 2
    window.controller.running = True
    assert MainWindowLifecycleMixin._confirm_close_with_optional_save(window) is True
    assert "stop_run" in window.cleanup_events

    FakeMessageBox.next_exec_result = 1
    window.saved_via_dialog = True
    assert MainWindowLifecycleMixin._confirm_close_with_optional_save(window) is True
    assert window.saved_cfg == "snapshot"
