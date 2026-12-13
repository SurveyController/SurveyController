from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from types import SimpleNamespace
from typing import ClassVar

import pytest
from openpyxl import Workbook
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.application.fakes import FakeEngine, FakePreferences, FakeProxy
from software.app.bootstrap import create_application_dependencies
from software.app.config import HTTP_MAX_THREADS
from software.application.errors import ProxyAuthenticationError
from software.core.config.schema import RuntimeConfig
from software.providers.registry import parse_survey
from software.ui.controller.run_controller import RunController
from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.dashboard.page import DashboardPage
from software.ui.pages.workbench.presenter import WorkbenchPresenter
from software.ui.pages.workbench.session import WorkbenchState
from software.ui.pages.workbench.strategy.page import QuestionStrategyPage
from software.ui.shell.wizard_step_bar import WizardStepBar
from wjx.provider import parser as wjx_parser


class _FakeController(QObject):
    surveyParsed = Signal(list, str)
    surveyParseFailed = Signal(str)
    surveySnapshotChanged = Signal(dict)
    runtimeSnapshotChanged = Signal(dict)
    runtimeUiStateChanged = Signal(dict)
    runStateChanged = Signal(bool)
    randomIpLoadingChanged = Signal(bool, str)

    def __init__(self) -> None:
        super().__init__()
        self.ai_settings = _FakeAiSettings()
        self.running = False
        self._starting = False
        self.adapter = object()
        self.survey_provider = "wjx"
        self.state = {
            "target": 10,
            "threads": 2,
            "random_ip_enabled": False,
            "proxy_source": "default",
            "answer_duration": (60, 120),
            "answer_datetime_window": ("", ""),
        }
        self.runtime_updates: list[dict] = []
        self.random_ip_toggle_requests: list[bool] = []
        self.parse_calls: list[str] = []
        self.stop_calls = 0
        self.resume_calls = 0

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
        self.runtime_updates.append(dict(updates))
        if emit:
            self.runtimeUiStateChanged.emit(dict(self.state))
        return dict(self.state)

    def sync_runtime_ui_state_from_config(self, cfg: RuntimeConfig, *, emit: bool = True):
        self.state.update(
            {
                "target": cfg.target,
                "threads": cfg.threads,
                "random_ip_enabled": cfg.random_ip_enabled,
                "proxy_source": cfg.proxy_source,
                "answer_duration": cfg.answer_duration,
                "answer_datetime_window": cfg.answer_datetime_window,
            }
        )
        if emit:
            self.runtimeUiStateChanged.emit(dict(self.state))
        return dict(self.state)

    def is_initializing(self) -> bool:
        return False

    def request_toggle_random_ip(self, enabled: bool, **_kwargs) -> bool:
        self.random_ip_toggle_requests.append(bool(enabled))
        self.set_runtime_ui_state(random_ip_enabled=bool(enabled))
        return True

    def parse_survey(self, url: str) -> None:
        self.parse_calls.append(url)

    def stop_run(self) -> None:
        self.stop_calls += 1

    def resume_run(self) -> None:
        self.resume_calls += 1

    def refresh_random_ip_counter(self, **_kwargs) -> None:
        return None


class _FakeAiSettings:
    providers: ClassVar[dict[str, dict[str, str]]] = {
        "custom": {
            "label": "OpenAI 兼容",
        },
    }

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

    def readiness_error(self, config=None) -> str:
        return ""

    async def test_connection(self) -> str:
        return "连接成功"


def _patch_page_dependencies(monkeypatch) -> None:
    import software.ui.pages.workbench.runtime_panel.random_ip_card as random_ip_card
    import software.ui.pages.workbench.shared.clipboard as clipboard_module

    monkeypatch.setattr(
        random_ip_card,
        "load_area_codes",
        lambda supported_only=True: [
            {"code": "110000", "name": "北京", "cities": [{"code": "110100", "name": "北京"}]}
        ],
    )
    monkeypatch.setattr(
        random_ip_card, "load_supported_area_codes", lambda: ({"110000", "110100"}, False)
    )
    monkeypatch.setattr(
        random_ip_card, "load_benefit_supported_areas", lambda force_refresh=False: []
    )
    proxy_settings = SimpleNamespace(
        source="default",
        custom_api_url="",
        default_area_code="",
        benefit_area_code="",
    )
    monkeypatch.setattr(random_ip_card, "get_proxy_settings", lambda: proxy_settings)
    monkeypatch.setattr(random_ip_card, "apply_proxy_area_code", lambda _code: None)
    monkeypatch.setattr(random_ip_card, "apply_proxy_source_settings", lambda _source, **_kw: None)
    monkeypatch.setattr(random_ip_card, "test_custom_proxy_api", lambda _url: (True, "", []))

    monkeypatch.setattr(
        clipboard_module.SurveyClipboardMixin, "_on_clipboard_changed", lambda self: None
    )


def test_dashboard_run_setup_builds_and_syncs_config_without_network(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    controller = _FakeController()
    state = WorkbenchState()
    strategy_page = QuestionStrategyPage()
    page = DashboardPage(controller, state, strategy_page)
    qtbot.addWidget(strategy_page)
    qtbot.addWidget(page)

    cfg = RuntimeConfig(target=7, threads=99, random_ip_enabled=True)
    page.apply_config(cfg)

    assert page.run_setup_panel.target_spin.value() == 7
    assert page.run_setup_panel.thread_card.slider.value() == HTTP_MAX_THREADS
    assert cfg.target == 7
    assert cfg.threads == 99
    assert cfg.answer_datetime_window == ("", "")


def test_workbench_shows_weixin_only_and_applies_ua_after_parsing(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    url = "https://v.wjx.cn/vm/ei3sVrE.aspx"
    html = """
    <script>var allowWeiXin=1;</script>
    <div id="divQuestion"><fieldset>
      <div topic="1" id="div1" type="1">
        <div class="topichtml">1. 测试题</div><input type="text" />
      </div>
    </fieldset></div>
    """

    async def get_page(request_url, **_kwargs):
        assert request_url == url
        return SimpleNamespace(text=html, raise_for_status=lambda: None)

    monkeypatch.setattr(wjx_parser.http_client, "aget", get_page)
    result = asyncio.run(parse_survey(url))
    assert result.definition.allow_weixin is True

    engine = FakeEngine()
    controller = RunController(
        dependencies=create_application_dependencies(
            runtime_engine=engine,
            preference_store=FakePreferences(),
            proxy_gateway=FakeProxy(),
        )
    )
    try:
        host = QWidget()
        qtbot.addWidget(host)
        host.step_bar = WizardStepBar(parent=host)
        presenter = WorkbenchPresenter(controller=controller, host=host)
        manual_ratios = {"wechat": 10, "mobile": 20, "pc": 70}
        presenter.apply_config(RuntimeConfig(random_ua_ratios=manual_ratios))
        page = presenter.dashboard
        panel = page.run_setup_panel
        page.url_edit.setText(url)
        page.parse_btn.click()
        assert engine.parsed_url == url
        engine.parse_future.set_result(result)
        qtbot.waitUntil(lambda: page.current_step() == "questions")

        step_bar = host.step_bar
        badge = step_bar.weixin_only_badge
        assert badge.text() == "仅微信可作答"
        assert not badge.isHidden()
        assert step_bar.layout().indexOf(badge) + 1 == step_bar.layout().indexOf(
            step_bar.context_label
        )
        assert not any("微信" in bar.content for bar in host.findChildren(InfoBar))
        assert panel.ua_switch.isChecked()
        assert panel.ua_ratio_slider.getValues() == {"wechat": 100, "mobile": 0, "pc": 0}
        assert panel.ua_switch.isEnabled()
        assert panel.ua_ratio_slider.isEnabled()
        assert presenter.state.snapshot().random_ua_ratios == manual_ratios
        assert not presenter.state.snapshot().random_ua_enabled

        page.open_run_setup_step()
        assert badge.isHidden()
        panel.ua_ratio_slider.sliders["mobile"].setValue(25)
        adjusted_ratios = {"wechat": 75, "mobile": 25, "pc": 0}
        assert panel.ua_ratio_slider.getValues() == adjusted_ratios
        assert presenter.run_coordinator.build_config().weixin_random_ua_ratios == adjusted_ratios
        panel.ua_switch.setChecked(False)
        assert not panel.ua_switch.isChecked()
        assert not panel.ua_ratio_slider.isEnabled()
        assert not presenter.run_coordinator.build_config().weixin_random_ua_enabled
        panel.ua_switch.setChecked(True)
        assert presenter.run_coordinator.build_config().weixin_random_ua_enabled
        assert panel.ua_ratio_slider.isEnabled()
        assert panel.ua_ratio_slider.getValues() == adjusted_ratios
        panel.ua_switch.setChecked(False)

        page.url_edit.setText("https://v.wjx.cn/vm/another.aspx")
        assert presenter.state.snapshot().allow_weixin is None
        assert panel.ua_switch.isEnabled()
        assert not panel.ua_switch.isChecked()
        assert panel.ua_ratio_slider.getValues() == manual_ratios
        assert presenter.run_coordinator.build_config().weixin_random_ua_enabled
        assert presenter.run_coordinator.build_config().weixin_random_ua_ratios == {
            "wechat": 100,
            "mobile": 0,
            "pc": 0,
        }
        panel.ua_switch.setChecked(True)
        assert panel.ua_ratio_slider.isEnabled()
        assert presenter.state.snapshot().random_ua_enabled
    finally:
        controller.request_shutdown_for_close()
        assert controller.wait_for_shutdown()


@pytest.mark.parametrize(
    ("provider", "warning"),
    [
        ("qq", "腾讯问卷暂不支持 Excel 反填"),
        ("credamo", "Credamo 见数暂不支持 Excel 反填"),
        ("wjx", None),
    ],
)
def test_question_step_selects_excel_reverse_fill_by_provider(
    monkeypatch, qtbot, provider, warning
) -> None:
    _patch_page_dependencies(monkeypatch)
    state = WorkbenchState()
    state.update_settings(survey_provider=provider)
    strategy_page = QuestionStrategyPage()
    page = DashboardPage(_FakeController(), state, strategy_page)
    qtbot.addWidget(strategy_page)
    qtbot.addWidget(page)
    page.open_inline_question_wizard(
        [QuestionEntry("single", [1, 1], question_num=1)],
        [SurveyQuestionMeta(num=1, title="题目", type_code="3", option_texts=["甲", "乙"])],
    )
    page.show()
    excel_option = page.mode_segmented.widget("reverse_fill")
    qtbot.waitUntil(excel_option.isVisible)

    qtbot.mouseClick(excel_option, Qt.MouseButton.LeftButton)

    expected_mode = "reverse_fill" if warning is None else "standard"
    expected_host = page.reverse_fill_host if warning is None else page.wizard_host
    assert page.current_fill_mode() == expected_mode
    assert page.mode_segmented.currentRouteKey() == expected_mode
    assert page.question_mode_stack.currentWidget() is expected_host
    assert [bar.content for bar in page.findChildren(InfoBar)] == (
        [] if warning is None else [warning]
    )


def test_dashboard_run_config_inherits_current_ai_preferences(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    controller = _FakeController()
    controller.ai_settings.settings = {
        "ai_mode": "provider",
        "provider": "custom",
        "api_key": "test-key",
        "base_url": "https://example.test/v1",
        "model": "test-model",
        "system_prompt": "用户提示词",
    }
    state = WorkbenchState()
    strategy_page = QuestionStrategyPage()
    page = DashboardPage(controller, state, strategy_page)
    qtbot.addWidget(page)
    qtbot.addWidget(strategy_page)
    cfg = RuntimeConfig()
    page.apply_config(cfg)
    assert cfg.ai_mode == "provider"
    assert cfg.ai_provider == "custom"
    assert cfg.ai_model == "test-model"
    assert cfg.ai_api_key == "test-key"
    assert cfg.ai_system_prompt == "用户提示词"
    assert controller.ai_settings.writes == []


def test_strategy_page_builds_rules_and_dimension_sections(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    page = QuestionStrategyPage()
    qtbot.addWidget(page)

    info = [
        SurveyQuestionMeta(num=1, title="性别", type_code="3", option_texts=["男", "女"]),
        SurveyQuestionMeta(num=2, title="满意度", type_code="3", option_texts=["高", "低"]),
    ]
    page.set_questions_info(info)
    page.set_rules(
        [
            {
                "condition_question_num": 1,
                "condition_option_indices": [0],
                "target_question_num": 2,
                "target_option_indices": [1],
                "condition_mode": "selected",
                "action_mode": "must_select",
            }
        ]
    )
    page.set_entries([QuestionEntry("single", [1, 1], question_num=1, dimension="体验")], info)
    page.set_dimension_groups(["体验", "未分组", "体验"])
    page._on_segment_changed("dimensions")

    assert page.rule_panel.table.rowCount() == 1
    assert page.rule_panel.table.item(0, 0).text().startswith("第1题")
    assert page.get_dimension_groups() == ["体验"]
    assert page.stack.currentWidget() is page.dimension_panel


def test_workbench_syncs_random_ip_state_to_run_setup(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    controller = _FakeController()
    host = QWidget()
    qtbot.addWidget(host)
    presenter = WorkbenchPresenter(controller=controller, host=host)

    presenter.apply_config(RuntimeConfig(random_ip_enabled=True))

    assert presenter.dashboard.run_setup_panel.random_ip_switch.isChecked()
    assert controller.random_ip_toggle_requests == []

    controller.state["random_ip_enabled"] = False
    controller.runtimeSnapshotChanged.emit(controller.get_runtime_snapshot())
    qtbot.waitUntil(lambda: not presenter.dashboard.run_setup_panel.random_ip_switch.isChecked())
    assert presenter.state.snapshot().random_ip_enabled is False


@pytest.mark.parametrize("enable_succeeded", [True, False])
def test_random_ip_switch_waits_for_balance(monkeypatch, qtbot, enable_succeeded) -> None:
    _patch_page_dependencies(monkeypatch)
    controller = _FakeController()
    host = QWidget()
    qtbot.addWidget(host)
    presenter = WorkbenchPresenter(controller=controller, host=host)
    panel = presenter.dashboard.run_setup_panel
    card = panel.random_ip_card
    read_snapshot = controller.get_runtime_snapshot
    quota_state = {"loading": False, "loading_message": ""}

    def snapshot():
        return {**read_snapshot(), "random_ip": dict(quota_state)}

    def request_toggle(enabled):
        controller.random_ip_toggle_requests.append(enabled)
        quota_state.update(loading=True, loading_message="正在连接随机 IP 账户")
        controller.runtimeSnapshotChanged.emit(snapshot())
        return True

    monkeypatch.setattr(controller, "get_runtime_snapshot", snapshot)
    monkeypatch.setattr(controller, "request_toggle_random_ip", request_toggle)

    card.switchButton.setChecked(True)

    assert not card.switchButton.isEnabled()
    assert not card.loadingRing.isHidden()
    assert card.loadingRing.property("surveycontroller_active")

    quota_state["loading_message"] = "正在同步服务端额度"
    controller.runtimeSnapshotChanged.emit(snapshot())
    QApplication.processEvents()
    assert not card.switchButton.isEnabled()

    controller.state["random_ip_enabled"] = enable_succeeded
    quota_state.update(loading=False, loading_message="")
    controller.runtimeSnapshotChanged.emit(snapshot())
    qtbot.waitUntil(card.switchButton.isEnabled)

    assert card.loadingRing.isHidden()
    assert not card.loadingRing.property("surveycontroller_active")
    assert card.switchButton.isChecked() is enable_succeeded
    assert controller.random_ip_toggle_requests == [True]


def test_workbench_user_edits_reach_saved_and_run_config(monkeypatch, qtbot, tmp_path) -> None:
    _patch_page_dependencies(monkeypatch)
    controller = _FakeController()
    host = QWidget()
    qtbot.addWidget(host)
    presenter = WorkbenchPresenter(controller=controller, host=host)
    panel = presenter.dashboard.run_setup_panel

    presenter.dashboard.url_edit.setText("https://www.wjx.cn/vm/draft.aspx")
    panel.target_spin.setValue(8)
    panel.thread_card.slider.setValue(3)
    source = tmp_path / "source.xlsx"
    source.write_bytes(b"placeholder")
    source_path = str(source)
    presenter.reverse_fill_page._apply_excel_source_path(source_path)
    panel.ai_section.ai_model_edit.setText("draft-model")
    panel.ai_section.ai_model_edit.editingFinished.emit()

    saved = presenter.build_current_config_snapshot()
    run = presenter.run_coordinator.build_config()
    for config in (saved, run):
        assert config.url == "https://www.wjx.cn/vm/draft.aspx"
        assert config.target == 8
        assert config.threads == 3
        assert config.reverse_fill_source_path == source_path
        assert config.reverse_fill_threads == 3
        assert config.ai_model == "draft-model"
    assert presenter.reverse_fill_page.url_edit.text() == saved.url


def test_excel_reverse_fill_proceeds_through_run_setup(monkeypatch, qtbot, tmp_path) -> None:
    _patch_page_dependencies(monkeypatch)
    source = tmp_path / "sample.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(["序号", "1、单选题"])
    sheet.append([1, 1])
    sheet.append([2, 2])
    workbook.save(source)
    workbook.close()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(source), ""))

    host = QWidget()
    qtbot.addWidget(host)
    controller = _FakeController()
    started: list[RuntimeConfig] = []
    monkeypatch.setattr(controller, "start_run", started.append, raising=False)
    presenter = WorkbenchPresenter(controller=controller, host=host)
    presenter.apply_config(
        RuntimeConfig(
            url="https://www.wjx.cn/vm/demo.aspx",
            survey_provider="wjx",
            question_entries=[QuestionEntry("single", [1, 1], question_num=1)],
            questions_info=[
                SurveyQuestionMeta(num=1, title="单选题", type_code="3", option_texts=["甲", "乙"])
            ],
        )
    )
    dashboard = presenter.dashboard
    dashboard.navigate_to_step("questions")
    dashboard.mode_segmented.widget("reverse_fill").click()
    workspace = presenter.reverse_fill_page.workspace_panel
    assert not workspace.start_btn.isEnabled()

    with ThreadPoolExecutor(max_workers=1) as executor:
        monkeypatch.setattr(
            controller,
            "submit_ui_task",
            lambda _label, task: executor.submit(asyncio.run, task()),
            raising=False,
        )
        workspace.select_file_btn.click()
        qtbot.waitUntil(workspace.start_btn.isEnabled)

    assert workspace.hero_metric_label.text() == "2 份"
    assert workspace.start_btn.text() == "下一步"
    workspace.start_btn.click()
    assert not started
    assert dashboard.current_step() == "run_setup"
    panel = dashboard.run_setup_panel
    assert not panel.target_spin.isEnabled()
    assert panel.target_spin.value() == 2

    panel.thread_card.slider.setValue(3)
    panel.start_btn.click()
    assert dashboard.current_step() == "execution"
    assert len(started) == 1
    assert started[0].reverse_fill_enabled
    assert started[0].target == 2
    assert started[0].threads == 3


def test_workbench_dimension_edit_commits_and_refreshes_reverse_fill(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    host = QWidget()
    qtbot.addWidget(host)
    presenter = WorkbenchPresenter(controller=_FakeController(), host=host)
    presenter.apply_config(
        RuntimeConfig(
            question_entries=[QuestionEntry("single", [1, 1], question_num=1, dimension="A")],
            questions_info=[SurveyQuestionMeta(num=1, title="Q1", type_code="3", options=2)],
            dimension_groups=["A", "B"],
        )
    )
    changes = []
    presenter.state.configChanged.connect(lambda _config, changed: changes.append(changed))

    presenter.strategy_page.dimension_panel._apply_entries_to_dimension([0], "B")

    assert presenter.state.snapshot().question_entries[0].dimension == "B"
    assert presenter.reverse_fill_page._question_entries[0].dimension == "B"
    assert any("question_entries" in changed for changed in changes)


def test_workbench_question_wizard_edits_current_draft(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    host = QWidget()
    qtbot.addWidget(host)
    presenter = WorkbenchPresenter(controller=_FakeController(), host=host)
    presenter.apply_config(
        RuntimeConfig(
            question_entries=[QuestionEntry("single", [1, 1], question_num=1, dimension="B")],
            questions_info=[SurveyQuestionMeta(num=1, title="Q1", type_code="3", options=2)],
            dimension_groups=["B"],
        )
    )

    def edit(entries, _info, _title):
        assert entries[0].dimension == "B"
        entries[0].custom_weights = [9.0, 1.0]
        return True

    monkeypatch.setattr(presenter.dashboard, "run_question_wizard", edit)
    presenter.open_reverse_fill_wizard([1])

    config = presenter.state.snapshot()
    assert config.question_entries[0].custom_weights == [9.0, 1.0]
    assert config.question_entries[0].dimension == "B"
    assert config.dimension_groups == ["B"]


def test_workbench_ready_snapshot_preserves_loaded_dimensions(monkeypatch, qtbot) -> None:
    _patch_page_dependencies(monkeypatch)
    host = QWidget()
    qtbot.addWidget(host)
    presenter = WorkbenchPresenter(controller=_FakeController(), host=host)
    config = RuntimeConfig(
        question_entries=[QuestionEntry("single", [1, 1], question_num=1, dimension="B")],
        questions_info=[SurveyQuestionMeta(num=1, title="Q1", type_code="3", options=2)],
        dimension_groups=["A", "B"],
    )
    presenter.apply_config(config)

    presenter.on_survey_snapshot_changed(
        {
            "phase": "ready",
            "url": config.url,
            "survey_title": config.survey_title,
            "questions_info": config.questions_info,
            "question_entries": config.question_entries,
        }
    )

    assert presenter.state.snapshot().dimension_groups == ["A", "B"]


def test_switching_to_custom_proxy_source_syncs_backend_policy_and_revalidates_official(
    monkeypatch, qtbot
) -> None:
    import software.network.proxy.policy.source as proxy_source_policy
    import software.ui.pages.workbench.runtime_panel.random_ip_card as random_ip_card

    _patch_page_dependencies(monkeypatch)
    monkeypatch.setattr(
        random_ip_card,
        "apply_proxy_source_settings",
        proxy_source_policy.apply_proxy_source_settings,
    )
    monkeypatch.setattr(proxy_source_policy, "_current_proxy_source", "default")
    monkeypatch.setattr(proxy_source_policy, "_proxy_api_url_override", None)

    proxy = FakeProxy()
    official_checks = []

    async def reject_official_account():
        official_checks.append(True)
        raise ProxyAuthenticationError("not_authenticated")

    monkeypatch.setattr(
        proxy, "is_custom_api_active", proxy_source_policy.is_custom_proxy_api_active
    )
    monkeypatch.setattr(proxy, "ensure_authenticated_session", reject_official_account)
    engine = FakeEngine()
    pending = []

    def submit_toggle(name, operation):
        assert name == "toggle_random_ip"
        future = Future()
        pending.append((operation, future))
        return future

    monkeypatch.setattr(engine, "submit_ui_task", submit_toggle)
    controller = RunController(
        dependencies=create_application_dependencies(
            runtime_engine=engine,
            preference_store=FakePreferences(),
            proxy_gateway=proxy,
        )
    )
    try:
        host = QWidget()
        qtbot.addWidget(host)
        presenter = WorkbenchPresenter(controller=controller, host=host)
        panel = presenter.dashboard.run_setup_panel
        card = panel.random_ip_card

        custom_index = card.proxyCombo.findData("custom")
        assert custom_index >= 0
        card.proxyCombo.setCurrentIndex(custom_index)

        assert proxy_source_policy.get_proxy_source() == "custom"
        assert proxy_source_policy.is_custom_proxy_api_active() is True

        card.customApiEdit.setText("not-a-valid-url")
        card.customApiEdit.editingFinished.emit()
        assert proxy_source_policy.get_custom_proxy_api_override() == ""
        assert proxy_source_policy.is_custom_proxy_api_active() is True

        api_url = "https://proxy.example.test/get?format=json"
        card.customApiEdit.setText(api_url)
        card.customApiEdit.editingFinished.emit()
        assert proxy_source_policy.get_custom_proxy_api_override() == api_url

        card.switchButton.setChecked(True)
        operation, future = pending.pop(0)
        future.set_result(asyncio.run(operation()))
        qtbot.waitUntil(lambda: card.switchButton.isChecked() and card.switchButton.isEnabled())
        assert official_checks == []

        default_index = card.proxyCombo.findData("default")
        assert default_index >= 0
        card.proxyCombo.setCurrentIndex(default_index)

        assert proxy_source_policy.get_proxy_source() == "default"
        assert not card.proxyCombo.isEnabled()
        assert not panel.start_btn.isEnabled()
        operation, future = pending.pop(0)
        future.set_result(asyncio.run(operation()))
        qtbot.waitUntil(lambda: card.proxyCombo.isEnabled() and panel.start_btn.isEnabled())
        assert official_checks == [True]
        assert not card.switchButton.isChecked()

        presenter.apply_config(RuntimeConfig(proxy_source="custom", custom_proxy_api=api_url))
        assert card.proxyCombo.currentData() == "custom"
        assert proxy_source_policy.get_proxy_source() == "custom"
        assert proxy_source_policy.get_custom_proxy_api_override() == api_url
        assert not pending
    finally:
        controller.request_shutdown_for_close()
        assert controller.wait_for_shutdown()
