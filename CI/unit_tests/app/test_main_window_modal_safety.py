from __future__ import annotations

from types import SimpleNamespace
from typing import Any, ClassVar, cast
from unittest.mock import patch

from software.ui.shell.main_window_parts.dialogs import MainWindowDialogsMixin
from software.ui.shell.main_window_parts.lifecycle import MainWindowLifecycleMixin


class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)

    def emit(self, *args) -> None:
        for callback in list(self.callbacks):
            callback(*args)

    def disconnect(self, callback) -> None:
        self.callbacks.remove(callback)


class _FakeDialogsWindow(MainWindowDialogsMixin):
    def __init__(self) -> None:
        self._thread_token: Any = object()
        self._async_dialog_refs = []
        self.destroyed = _FakeSignal()
        self._task_result_tray_icon = None
        self.visible = True
        self.minimized = False
        self.window_obj = None
        self.window_icon = "icon"

    def thread(self):
        return cast(Any, self._thread_token)

    def isVisible(self) -> bool:
        return self.visible

    def isMinimized(self) -> bool:
        return self.minimized

    def window(self):
        return self.window_obj

    def windowIcon(self):
        return cast(Any, self.window_icon)


class _FakeTitleLabel:
    def __init__(self) -> None:
        self.format = None
        self.text = ""
        self.adjusted = 0

    def setTextFormat(self, fmt) -> None:
        self.format = fmt

    def setText(self, text: str) -> None:
        self.text = str(text)

    def adjustSize(self) -> None:
        self.adjusted += 1


class _FakeLifecycleWindow(MainWindowLifecycleMixin):
    def __init__(self) -> None:
        self._close_request_pending = False
        self._close_request_confirmed = False
        self._is_closing = False
        self.close_called = 0
        self.confirm_result = True
        self.cleanup_called = 0
        self._skip_save_on_close = False
        self.persist_calls = 0
        self.saved_cfg = None
        self.saved_via_dialog = True
        self.cleanup_events = []
        self._random_ip_quota_auto_sync_timer = SimpleNamespace(
            stop=lambda: self._record("quota_timer")
        )
        self._boot_splash = SimpleNamespace(cleanup=lambda: self._record("boot_splash"))
        self._quota_redeem_dialog = SimpleNamespace(close=lambda: self._record("quota_dialog"))
        self._async_dialog_refs = [
            SimpleNamespace(close=lambda: self._record("async1")),
            SimpleNamespace(close=lambda: self._record("async2")),
        ]
        self.controller = SimpleNamespace(
            request_shutdown_for_close=lambda: self._record("shutdown"),
            config=None,
            running=False,
            _starting=False,
            is_initializing=lambda: False,
            stop_run=lambda: self._record("stop_run"),
            refresh_random_ip_counter=lambda **_kwargs: self._record("refresh_counter"),
            load_saved_config=lambda strict=False: SimpleNamespace(
                question_entries=["q1"],
                questions_info=["info1"],
                answer_rules=["rule1"],
                dimension_groups=["dim1"],
            ),
        )
        self.dashboard = SimpleNamespace(
            _is_closing=False,
            execution_panel=SimpleNamespace(cleanup=lambda: self._record("log_timer")),
            update_random_ip_counter=lambda count, limit, custom_api: self._record(
                ("counter", count, limit, custom_api)
            ),
        )
        self.workbench = SimpleNamespace(
            apply_config=lambda cfg: self._record(("workbench_apply", cfg)),
            build_current_config_snapshot=lambda: "snapshot",
        )
        self.workbench_state = SimpleNamespace(
            get_entries=lambda: ["entry1"],
            questions_info=["infoA"],
            entries=["entryA"],
            entry_questions_info=["entryInfoA"],
            set_entries=lambda entries, info: self._record(("set_entries", entries, info)),
        )
        self.strategy_page = SimpleNamespace(
            set_questions_info=lambda info: self._record(("set_questions_info", info)),
            set_entries=lambda entries, info: self._record(("strategy_entries", entries, info)),
            set_rules=lambda rules: self._record(("rules", rules)),
            set_dimension_groups=lambda groups: self._record(("groups", groups)),
        )
        self._base_window_title = "SurveyController"
        self.titleBar = SimpleNamespace(titleLabel=_FakeTitleLabel())

    def _record(self, item) -> None:
        self.cleanup_events.append(item)

    def close(self) -> bool:
        self.close_called += 1
        return True

    def _confirm_close_with_optional_save(self) -> bool:
        return self.confirm_result

    def _cleanup_runtime_resources_on_close(self) -> None:
        self.cleanup_called += 1

    def _persist_last_session_log(self) -> None:
        self.persist_calls += 1

    def _collect_current_config_snapshot(self):
        self.saved_cfg = cast(Any, "snapshot")
        return self.saved_cfg

    def _save_config_via_dialog(self, cfg) -> bool:
        self.saved_cfg = cfg
        return self.saved_via_dialog


class _FakeWidgetButton:
    def __init__(self) -> None:
        self.text = ""
        self.hidden = False
        self.clicked = _FakeSignal()

    def setText(self, text: str) -> None:
        self.text = str(text)

    def hide(self) -> None:
        self.hidden = True


class _FakeButtonLayout:
    def __init__(self) -> None:
        self.inserted = []

    def insertWidget(self, index: int, widget) -> None:
        self.inserted.append((int(index), widget))


class _FakeMessageBox:
    next_exec_result: Any = True
    instances: ClassVar[list[_FakeMessageBox]] = []

    def __init__(self, title: str, message: str, _parent) -> None:
        self.title = title
        self.message = message
        self.yesButton = _FakeWidgetButton()
        self.cancelButton = _FakeWidgetButton()
        self.buttonLayout = _FakeButtonLayout()
        self.destroyed = _FakeSignal()
        self.opened = False
        self.done_calls = []
        self.finished = _FakeSignal()
        _FakeMessageBox.instances.append(self)

    def exec(self):
        return self.next_exec_result

    def open(self) -> None:
        self.opened = True

    def setAttribute(self, *_args) -> None:
        return

    def done(self, value: int) -> None:
        self.done_calls.append(int(value))


class _FakePushButton:
    def __init__(self, text: str, _parent=None) -> None:
        self.text = str(text)
        self.clicked = _FakeSignal()


class MainWindowModalSafetyTests:
    def test_track_async_dialog_and_message_boxes(self) -> None:
        _FakeMessageBox.instances.clear()
        window = _FakeDialogsWindow()
        logs = []
        with (
            patch("software.ui.shell.main_window_parts.dialogs.MessageBox", _FakeMessageBox),
            patch(
                "software.ui.shell.main_window_parts.dialogs.log_action",
                side_effect=lambda *args, **kwargs: logs.append((args, kwargs)),
            ),
            patch.object(window, "_dispatch_to_ui_async", side_effect=lambda func: func()),
        ):
            accepted = window.request_confirm_dialog("确认", "继续吗")
            message_box = _FakeMessageBox.instances[-1]
            assert message_box.opened is True
            assert accepted.done() is False
            message_box.finished.emit(1)
            assert accepted.result() is True
            message = window.show_message_dialog("消息", "已打开")
            message_box = _FakeMessageBox.instances[-1]
            message_box.finished.emit(0)
            assert message.result() is False
        assert len(logs) == 4
        assert len(window._async_dialog_refs) == 2
        for box in list(_FakeMessageBox.instances):
            box.destroyed.emit()
        assert window._async_dialog_refs == []

    def test_parent_destruction_rejects_pending_confirmation(self) -> None:
        window = _FakeDialogsWindow()
        with (
            patch("software.ui.shell.main_window_parts.dialogs.MessageBox", _FakeMessageBox),
            patch.object(window, "_dispatch_to_ui_async", side_effect=lambda func: func()),
        ):
            result = window.request_confirm_dialog("确认", "继续吗")
        assert not result.done()
        window.destroyed.emit()
        assert result.result() is False

    def test_schedule_deferred_close_confirmation_retries_close_after_prompt(self) -> None:
        window = _FakeLifecycleWindow()
        with patch(
            "software.ui.shell.main_window_parts.lifecycle.QTimer.singleShot",
            side_effect=lambda _ms, _receiver, func: func(),
        ):
            window._schedule_deferred_close_confirmation()
        assert not window._close_request_pending
        assert window._close_request_confirmed
        assert window.close_called == 1

    def test_schedule_deferred_close_confirmation_stops_when_user_cancels(self) -> None:
        window = _FakeLifecycleWindow()
        window.confirm_result = False
        with patch(
            "software.ui.shell.main_window_parts.lifecycle.QTimer.singleShot",
            side_effect=lambda _ms, _receiver, func: func(),
        ):
            window._schedule_deferred_close_confirmation()
        assert not window._close_request_pending
        assert not window._close_request_confirmed
        assert window.close_called == 0

    def test_cleanup_runtime_resources_on_close_stops_all_known_resources(self) -> None:
        window = _FakeLifecycleWindow()
        MainWindowLifecycleMixin._cleanup_runtime_resources_on_close(window)
        assert window._is_closing is True
        assert window.dashboard._is_closing is True
        assert window.cleanup_events == [
            "quota_timer",
            "shutdown",
            "boot_splash",
            "log_timer",
            "quota_dialog",
            "async1",
            "async2",
        ]

    def test_save_config_via_dialog_and_close_confirmation_paths(self) -> None:
        _FakeMessageBox.instances.clear()
        window = _FakeLifecycleWindow()
        with (
            patch(
                "software.ui.shell.main_window_parts.lifecycle.QFileDialog.getSaveFileName",
                return_value=("D:/cfg.json", "json"),
            ),
            patch("software.io.config.store.save_config") as save_mock,
            patch(
                "software.ui.shell.main_window_parts.lifecycle.get_user_config_directory",
                return_value="D:/configs",
            ),
            patch("software.ui.shell.main_window_parts.lifecycle.os.makedirs"),
        ):
            assert MainWindowLifecycleMixin._save_config_via_dialog(window, "cfg") is True
        save_mock.assert_called_once_with("cfg", "D:/cfg.json", include_secrets=True)

        with (
            patch(
                "software.ui.shell.main_window_parts.lifecycle.QFileDialog.getSaveFileName",
                return_value=("", "json"),
            ),
            patch("software.ui.shell.main_window_parts.lifecycle.MessageBox", _FakeMessageBox),
            patch(
                "software.ui.shell.main_window_parts.lifecycle.get_user_config_directory",
                return_value="D:/configs",
            ),
            patch("software.ui.shell.main_window_parts.lifecycle.os.makedirs"),
        ):
            _FakeMessageBox.next_exec_result = False
            assert MainWindowLifecycleMixin._save_config_via_dialog(window, "cfg") is False
            _FakeMessageBox.next_exec_result = True
            assert MainWindowLifecycleMixin._save_config_via_dialog(window, "cfg") is True

        settings = SimpleNamespace(value=lambda _key: True)
        with (
            patch(
                "software.ui.shell.main_window_parts.lifecycle.app_settings",
                return_value=settings,
            ),
            patch(
                "software.ui.shell.main_window_parts.lifecycle.get_bool_from_qsettings",
                return_value=True,
            ),
            patch("software.ui.shell.main_window_parts.lifecycle.MessageBox", _FakeMessageBox),
            patch("software.ui.shell.main_window_parts.lifecycle.PushButton", _FakePushButton),
        ):
            _FakeMessageBox.next_exec_result = 0
            assert MainWindowLifecycleMixin._confirm_close_with_optional_save(window) is False
            _FakeMessageBox.next_exec_result = 2
            window.controller.running = True
            assert MainWindowLifecycleMixin._confirm_close_with_optional_save(window) is True
            assert "stop_run" in window.cleanup_events
            _FakeMessageBox.next_exec_result = 1
            window.saved_via_dialog = True
            assert MainWindowLifecycleMixin._confirm_close_with_optional_save(window) is True
            assert window.saved_cfg == "snapshot"
