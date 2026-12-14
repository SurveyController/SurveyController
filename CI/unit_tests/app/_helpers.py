from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import ClassVar

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillQuestionPlan,
    ReverseFillSpec,
)

from software.core.config.schema import RuntimeConfig


def init_wizard_host_maps(obj: object) -> None:
    names = [
        "slider_map",
        "multilevel_map",
        "matrix_row_slider_map",
        "text_edit_map",
        "text_add_btn_map",
        "location_combo_map",
        "text_random_mode_map",
        "text_random_int_min_edit_map",
        "text_random_int_max_edit_map",
        "multi_text_blank_integer_range_edits",
        "option_fill_state_map",
        "attached_select_slider_map",
        "bias_preset_map",
        "ai_check_map",
        "multi_text_blank_radio_groups",
        "multi_text_blank_ai_checkboxes",
    ]
    for attr in names:
        setattr(obj, attr, {})


class FakeSignal:
    def __init__(self) -> None:
        self.callbacks: list[Callable[..., object]] = []
        self.emitted: list[tuple[object, ...]] = []

    def connect(self, cb: Callable[..., object]) -> None:
        self.callbacks.append(cb)

    def disconnect(self, cb: Callable[..., object]) -> None:
        self.callbacks.remove(cb)

    def emit(self, *args: object) -> None:
        self.emitted.append(args)
        for cb in list(self.callbacks):
            cb(*args)


class FakeSettings:
    def __init__(self, initial: dict[str, object] | None = None) -> None:
        self.data: dict[str, object] = dict(initial or {})
        self.cleared = self.synced = False

    def value(self, key: str, default=None):
        return self.data.get(key, default)

    def setValue(self, key: str, value) -> None:
        self.data[key] = value

    def remove(self, key: str) -> None:
        self.data.pop(key, None)

    def clear(self) -> None:
        self.cleared = True
        self.data.clear()

    def sync(self) -> None:
        self.synced = True


class FakeInfoBar:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, level: str):
        return lambda *args, **kwargs: self.calls.append((level, args, kwargs))


class FakeMessageBox:
    next_exec_result: bool | int = True
    instances: ClassVar[list[FakeMessageBox]] = []

    def __init__(self, title: str, message: str, parent=None) -> None:
        self.title, self.message, self.content, self.parent = title, message, message, parent
        self.yesButton, self.cancelButton = (
            SimpleNamespace(clicked=FakeSignal(), setText=lambda _t: None, hide=lambda: None)
            for _ in range(2)
        )
        self.buttonLayout = SimpleNamespace(insertWidget=lambda _i, _w: None)
        self.destroyed, self.finished, self.opened = FakeSignal(), FakeSignal(), False
        FakeMessageBox.instances.append(self)

    def exec(self):
        return self.next_exec_result

    def open(self) -> None:
        self.opened = True

    def setAttribute(self, *_args) -> None:
        return

    def done(self, _value: int) -> None:
        return


class FakeAiSettings:
    providers: ClassVar[dict[str, dict[str, str]]] = {"custom": {"label": "OpenAI 兼容"}}

    def __init__(self) -> None:
        self.settings = {
            "ai_mode": "provider",
            "provider": "custom",
            "api_key": "",
            "base_url": "",
            "api_protocol": "auto",
            "model": "",
            "system_prompt": "默认提示",
        }
        self.writes: list[dict] = []

    def default_system_prompt(self) -> str:
        return "默认提示"

    def get_settings(self) -> dict:
        return dict(self.settings)

    def save_settings(self, **values) -> None:
        self.writes.append(dict(values))
        self.settings.update(values)

    def reset_settings(self) -> None:
        self.settings.clear()


class FakeWorkbenchController(QObject):
    surveyParsed = Signal(list, str)
    surveyParseFailed = Signal(str)
    surveySnapshotChanged = Signal(dict)
    runtimeSnapshotChanged = Signal(dict)
    runtimeUiStateChanged = Signal(dict)
    runStateChanged = Signal(bool)
    randomIpLoadingChanged = Signal(bool, str)

    def __init__(self) -> None:
        super().__init__()
        self.ai_settings, self.adapter, self.survey_provider = FakeAiSettings(), object(), "wjx"
        self.running = self._starting = False
        self.state = {
            "target": 10,
            "threads": 2,
            "random_ip_enabled": False,
            "proxy_source": "default",
            "answer_duration": (60, 120),
            "answer_datetime_window": ("", ""),
        }
        self.random_ip_toggle_requests: list[bool] = []
        self.parse_calls: list[str] = []

    def get_runtime_ui_state(self):
        return dict(self.state)

    def get_runtime_snapshot(self):
        return {
            "settings": dict(self.state),
            "random_ip": {"loading": False, "loading_message": ""},
            "running": bool(self.running),
            "paused": False,
            "status_text": "等待配置...",
            "progress": {"current": 0, "target": 0},
            "threads": {"rows": [], "num_threads": 0, "per_thread_target": 0},
        }

    def get_survey_snapshot(self):
        return {"survey_provider": self.survey_provider, "question_entries": []}

    def set_runtime_ui_state(self, emit: bool = True, **updates):
        self.state.update(updates)
        if emit:
            self.runtimeUiStateChanged.emit(dict(self.state))
        return dict(self.state)

    def sync_runtime_ui_state_from_config(self, cfg: RuntimeConfig, *, emit: bool = True):
        return self.set_runtime_ui_state(emit=emit, **{k: getattr(cfg, k) for k in self.state})

    def is_initializing(self) -> bool:
        return False

    def request_toggle_random_ip(self, enabled: bool, **_kwargs) -> bool:
        self.random_ip_toggle_requests.append(bool(enabled))
        self.set_runtime_ui_state(random_ip_enabled=bool(enabled))
        return True

    def parse_survey(self, url: str) -> None:
        self.parse_calls.append(url)

    def refresh_random_ip_counter(self, **_kwargs) -> None:
        return None


def patch_workbench_dependencies(monkeypatch) -> None:
    import software.ui.pages.workbench.runtime_panel.random_ip_card as card
    import software.ui.pages.workbench.shared.clipboard as clipboard

    ps = SimpleNamespace(
        source="default", custom_api_url="", default_area_code="", benefit_area_code=""
    )
    areas = [{"code": "110000", "name": "北京", "cities": [{"code": "110100", "name": "北京"}]}]
    for name, fn in (
        ("load_area_codes", lambda supported_only=True: areas),
        ("load_supported_area_codes", lambda: ({"110000", "110100"}, False)),
        ("load_benefit_supported_areas", lambda force_refresh=False: []),
        ("get_proxy_settings", lambda: ps),
        ("apply_proxy_area_code", lambda _code: None),
        ("apply_proxy_source_settings", lambda _source, **_kw: None),
        ("test_custom_proxy_api", lambda _url: (True, "", [])),
    ):
        monkeypatch.setattr(card, name, fn)
    monkeypatch.setattr(clipboard.SurveyClipboardMixin, "_on_clipboard_changed", lambda self: None)


def make_workbench_presenter(monkeypatch, qtbot, controller=None, *, patch: bool = True):
    from software.ui.pages.workbench.presenter import WorkbenchPresenter

    if patch:
        patch_workbench_dependencies(monkeypatch)
    ctrl = controller if controller is not None else FakeWorkbenchController()
    host = QWidget()
    qtbot.addWidget(host)
    return WorkbenchPresenter(controller=ctrl, host=host), ctrl, host


def make_rf_plan(
    question_num: int = 1,
    title: str = "性别",
    question_type: str = "single",
    status: str = REVERSE_FILL_STATUS_REVERSE,
    column_headers: list[str] | None = None,
    **kwargs,
) -> ReverseFillQuestionPlan:
    return ReverseFillQuestionPlan(
        question_num=question_num,
        title=title,
        question_type=question_type,
        status=status,
        column_headers=[] if column_headers is None else column_headers,
        **kwargs,
    )


def make_rf_spec(
    source_path: str = "demo.xlsx",
    *,
    samples: int = 5,
    available: int | None = None,
    start_row: int = 1,
    detected_format: str = REVERSE_FILL_FORMAT_AUTO,
    question_plans: list[ReverseFillQuestionPlan] | None = None,
    issues: list | None = None,
) -> ReverseFillSpec:
    avail = samples if available is None else available
    return ReverseFillSpec(
        source_path=source_path,
        selected_format=REVERSE_FILL_FORMAT_AUTO,
        detected_format=detected_format,
        start_row=start_row,
        total_samples=samples,
        available_samples=avail,
        target_num=avail,
        question_plans=list(question_plans or []),
        issues=list(issues or []),
    )


def assert_attrs(obj: object, expected: dict[str, object]) -> None:
    assert {k: getattr(obj, k) for k in expected} == expected
