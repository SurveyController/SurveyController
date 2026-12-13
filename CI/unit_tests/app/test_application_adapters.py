from __future__ import annotations

import threading

from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage

from CI.unit_tests.application.fakes import FakeEngine, FakePreferences
from software.app.ai_settings_adapter import PythonAiSettingsAdapter
from software.app.bootstrap import create_application_dependencies
from software.app.preferences_adapter import QSettingsPreferences
from software.application.events import event_payload
from software.application.interactions import InteractionBroker, InteractionKind, InteractionRequest
from software.application.preferences import PreferencesService
from software.ui.adapters.qr_image import qr_pixel_buffer
from software.ui.controller.run_controller import RunController
from software.ui.controller.ui_dispatcher import UiCallbackDispatcher, UiDispatchError


def _controller() -> RunController:
    return RunController(
        dependencies=create_application_dependencies(
            runtime_engine=FakeEngine(), preference_store=FakePreferences()
        )
    )


def test_qsettings_adapter_keeps_existing_keys_and_python_values(tmp_path):
    path = str(tmp_path / "preferences.ini")
    old = QSettings(path, QSettings.Format.IniFormat)
    for k, v in (
        ("config_directory", "D:/已有配置"),
        ("ai/provider", "custom"),
        ("existing_preference", True),
    ):
        old.setValue(k, v)
    old.sync()
    prefs = PreferencesService(QSettingsPreferences(QSettings(path, QSettings.Format.IniFormat)))
    assert (prefs.get("config_directory"), prefs.get("ai/provider")) == ("D:/已有配置", "custom")
    prefs.set("auto_save_log_retention_count", 20)
    assert (old.value("auto_save_log_retention_count"), old.value("existing_preference")) == (
        20,
        True,
    )


def test_ai_adapter_uses_injected_preferences_and_existing_keys():
    store = FakePreferences()
    for k, v in (
        ("ai/provider", "custom"),
        ("ai/api_key", "legacy-key"),
        ("ai/base_url", "https://example.test/v1"),
        ("ai/model", "test-model"),
    ):
        store.setValue(k, v)
    create_application_dependencies(runtime_engine=FakeEngine(), preference_store=store)
    adapter = PythonAiSettingsAdapter()
    assert adapter.get_settings()["api_key"] == ""
    adapter.save_settings(api_key="fake-key")
    assert adapter.get_settings()["api_key"] == "fake-key"
    adapter.save_settings(model="next-model")
    assert store.values["ai/model"] == "next-model"
    adapter.reset_settings()
    assert store.values == {"ai/api_key": "legacy-key"}


def test_qt_controller_preserves_queued_snapshot_and_event_order(qtbot):
    controller, observed = _controller(), []
    controller.runtimeSnapshotChanged.connect(lambda snap: observed.append(("state", snap)))
    controller.controllerEvent.connect(lambda ev: observed.append(("event", ev)))

    def worker():
        controller._command_service.apply_runtime_patch(
            {"phase": "initializing", "initialization": {"active": True, "stage": "preparing"}}
        )
        controller._command_service.emit_event(event_payload("run_finished"))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(2)
    qtbot.waitUntil(lambda: len(observed) == 2)
    assert [kind for kind, _ in observed] == ["state", "event"]
    assert observed[0][1]["status_text"] == "正在初始化"
    assert observed[0][1]["initialization"]["logs"] == ["正在初始化"]
    assert observed[1][1] == {"type": "run_finished"}
    controller._command_service.shutdown_for_close(0)


def test_qt_controller_responds_to_application_interaction(qtbot):
    controller, events = _controller(), []
    controller.controllerEvent.connect(events.append)
    reply = controller._interactions.request(
        InteractionRequest.create(InteractionKind.QUOTA, "random_ip_required")
    )
    assert events[-1]["type"] == "open_quota_request_form" and not reply.done()
    controller.respond_to_interaction(events[-1]["request_id"], True)
    assert reply.result(0) is True
    controller._command_service.shutdown_for_close(0)


def test_dispatch_and_interaction_failures_do_not_hang(qtbot):
    dispatcher = UiCallbackDispatcher(lambda: (_ for _ in ()).throw(RuntimeError("destroyed")))
    calls, errors = [], []

    def worker():
        try:
            dispatcher.dispatch_async(lambda: calls.append(threading.get_ident()))
        except UiDispatchError as exc:
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(2)
    dispatcher.drain()
    assert len(errors) == 1 and calls == []

    broker = InteractionBroker(lambda _req: (_ for _ in ()).throw(UiDispatchError("closed")))
    reply = broker.request(InteractionRequest.create(InteractionKind.QUOTA, "random_ip_required"))
    assert reply.result(timeout=0) is False


def test_qimage_conversion_owns_pixels_and_removes_row_padding(tmp_path):
    image = QImage(3, 2, QImage.Format.Format_Grayscale8)
    image.fill(127)
    pixels = qr_pixel_buffer(image)
    assert pixels is not None and pixels.shape == (2, 3) and pixels.tobytes() == bytes([127] * 6)
    image.fill(0)
    assert pixels.tobytes() == bytes([127] * 6)
    path = str(tmp_path / "image.png")
    assert image.save(path)
    loaded = qr_pixel_buffer(path)
    assert loaded is not None and loaded.tobytes() == bytes(6) and qr_pixel_buffer(QImage()) is None
