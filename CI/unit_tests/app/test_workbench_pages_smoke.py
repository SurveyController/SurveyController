from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from openpyxl import Workbook
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import (
    FakeWorkbenchController,
    assert_attrs,
    make_workbench_presenter,
    patch_workbench_dependencies,
)
from CI.unit_tests.application.fakes import FakeEngine, FakePreferences, FakeProxy
from software.app.bootstrap import create_application_dependencies
from software.app.config import HTTP_MAX_THREADS
from software.application.errors import ProxyAuthenticationError
from software.core.config.schema import RuntimeConfig
from software.providers.registry import parse_survey
from software.ui.controller.run_controller import RunController
from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.presenter import WorkbenchPresenter
from software.ui.shell.wizard_step_bar import WizardStepBar
from wjx.provider import parser as wjx_parser


class _WorkbenchHost(QWidget):
    step_bar: WizardStepBar


@contextmanager
def _run_controller(engine=None, proxy=None):
    ctrl = RunController(
        dependencies=create_application_dependencies(
            runtime_engine=engine or FakeEngine(),
            preference_store=FakePreferences(),
            proxy_gateway=proxy or FakeProxy(),
        )
    )
    try:
        yield ctrl
    finally:
        ctrl.request_shutdown_for_close()
        assert ctrl.wait_for_shutdown()


def _commit_edit(edit, text: str) -> None:
    edit.setText(text)
    edit.editingFinished.emit()


def test_dashboard_run_setup_and_ai_preferences(monkeypatch, qtbot) -> None:
    controller = FakeWorkbenchController()
    controller.ai_settings.settings.update(
        api_key="test-key",
        base_url="https://example.test/v1",
        model="test-model",
        system_prompt="用户提示词",
    )
    presenter, _, _ = make_workbench_presenter(monkeypatch, qtbot, controller)
    page = presenter.dashboard
    cfg = RuntimeConfig(target=7, threads=99, random_ip_enabled=True)
    page.apply_config(cfg)
    alpha = page.run_setup_panel.alpha_edit
    assert alpha.text() == alpha.placeholderText() == "0.75"
    for value, valid in [("0.59", False), ("0.60", True), ("0.95", True), ("0.96", False)]:
        alpha.setText(value)
        assert alpha.hasAcceptableInput() is valid
    alpha.clear()
    alpha.editingFinished.emit()
    assert alpha.text() == "0.75"
    assert page.run_setup_panel.target_spin.value() == 7
    assert page.run_setup_panel.thread_card.slider.value() == HTTP_MAX_THREADS
    assert_attrs(
        cfg,
        dict(
            target=7,
            threads=99,
            answer_datetime_window=("", ""),
            ai_mode="provider",
            ai_provider="custom",
            ai_model="test-model",
            ai_api_key="test-key",
            ai_system_prompt="用户提示词",
        ),
    )
    assert controller.ai_settings.writes == []


def test_workbench_shows_weixin_only_and_applies_ua_after_parsing(monkeypatch, qtbot) -> None:
    patch_workbench_dependencies(monkeypatch)
    url = "https://v.wjx.cn/vm/ei3sVrE.aspx"
    html = (
        '<script>var allowWeiXin=1;</script><div id="divQuestion"><fieldset>'
        '<div topic="1" id="div1" type="1"><div class="topichtml">1. 测试题</div>'
        '<input type="text" /></div></fieldset></div>'
    )

    async def get_page(request_url, **_kw):
        assert request_url == url
        return SimpleNamespace(text=html, raise_for_status=lambda: None)

    monkeypatch.setattr(wjx_parser.http_client, "aget", get_page)
    result = asyncio.run(parse_survey(url))
    assert result.definition is not None and result.definition.allow_weixin is True

    engine = FakeEngine()
    with _run_controller(engine=engine) as controller:
        host = _WorkbenchHost()
        qtbot.addWidget(host)
        host.step_bar = WizardStepBar(parent=host)
        presenter = WorkbenchPresenter(controller=controller, host=host)
        manual = {"wechat": 10, "mobile": 20, "pc": 70}
        presenter.apply_config(RuntimeConfig(random_ua_ratios=manual))
        page, panel = presenter.dashboard, presenter.dashboard.run_setup_panel
        page.url_edit.setText(url)
        page.parse_btn.click()
        assert engine.parsed_url == url
        engine.parse_future.set_result(result)
        qtbot.waitUntil(lambda: page.current_step() == "questions")

        sb, badge = host.step_bar, host.step_bar.weixin_only_badge
        assert badge.text() == "仅微信可作答" and not badge.isHidden()
        layout = sb.layout()
        assert layout is not None and layout.indexOf(badge) + 1 == layout.indexOf(sb.context_label)
        assert not any("微信" in b.content for b in host.findChildren(InfoBar))
        assert (
            panel.ua_switch.isChecked()
            and panel.ua_switch.isEnabled()
            and panel.ua_ratio_slider.isEnabled()
        )
        assert panel.ua_ratio_slider.getValues() == {"wechat": 100, "mobile": 0, "pc": 0}
        assert presenter.state.snapshot().random_ua_ratios == manual
        assert not presenter.state.snapshot().random_ua_enabled

        page.open_run_setup_step()
        assert badge.isHidden()
        panel.ua_ratio_slider.sliders["mobile"].setValue(25)
        adj = {"wechat": 75, "mobile": 25, "pc": 0}
        assert panel.ua_ratio_slider.getValues() == adj
        assert presenter.run_coordinator.build_config().weixin_random_ua_ratios == adj

        panel.ua_switch.setChecked(False)
        assert not panel.ua_switch.isChecked() and not panel.ua_ratio_slider.isEnabled()
        assert not presenter.run_coordinator.build_config().weixin_random_ua_enabled
        panel.ua_switch.setChecked(True)
        assert presenter.run_coordinator.build_config().weixin_random_ua_enabled
        assert panel.ua_ratio_slider.isEnabled() and panel.ua_ratio_slider.getValues() == adj
        panel.ua_switch.setChecked(False)

        page.url_edit.setText("https://v.wjx.cn/vm/another.aspx")
        assert presenter.state.snapshot().allow_weixin is None
        assert panel.ua_switch.isEnabled() and not panel.ua_switch.isChecked()
        assert panel.ua_ratio_slider.getValues() == manual
        built = presenter.run_coordinator.build_config()
        assert built.weixin_random_ua_enabled and built.weixin_random_ua_ratios == {
            "wechat": 100,
            "mobile": 0,
            "pc": 0,
        }
        panel.ua_switch.setChecked(True)
        assert panel.ua_ratio_slider.isEnabled() and presenter.state.snapshot().random_ua_enabled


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
    presenter, _, host = make_workbench_presenter(monkeypatch, qtbot)
    presenter.state.update_settings(survey_provider=provider)
    page = presenter.dashboard
    page.open_inline_question_wizard(
        [QuestionEntry("single", [1, 1], question_num=1)],
        [SurveyQuestionMeta(num=1, title="题目", type_code="3", option_texts=["甲", "乙"])],
    )
    host.show()
    opt = page.mode_segmented.widget("reverse_fill")
    qtbot.waitUntil(opt.isVisible)
    qtbot.mouseClick(opt, Qt.MouseButton.LeftButton)

    mode = "reverse_fill" if warning is None else "standard"
    host_w = page.reverse_fill_host if warning is None else page.wizard_host
    assert page.current_fill_mode() == mode and page.mode_segmented.currentRouteKey() == mode
    assert page.question_mode_stack.currentWidget() is host_w
    assert [b.content for b in host.findChildren(InfoBar)] == ([] if warning is None else [warning])


def test_strategy_page_and_workbench_dimensions_wizard_snapshot(monkeypatch, qtbot) -> None:
    presenter, _, _ = make_workbench_presenter(monkeypatch, qtbot)
    info = [
        SurveyQuestionMeta(num=1, title="性别", type_code="3", option_texts=["男", "女"]),
        SurveyQuestionMeta(num=2, title="满意度", type_code="3", option_texts=["高", "低"]),
    ]
    sp = presenter.strategy_page
    sp.set_questions_info(info)
    sp.set_rules(
        [
            dict(
                condition_question_num=1,
                condition_option_indices=[0],
                target_question_num=2,
                target_option_indices=[1],
                condition_mode="selected",
                action_mode="must_select",
            )
        ]
    )
    sp.set_entries([QuestionEntry("single", [1, 1], question_num=1, dimension="体验")], info)
    sp.set_dimension_groups(["体验", "未分组", "体验"])
    sp._on_segment_changed("dimensions")
    assert (
        sp.rule_panel.rule_list.count() == 1 and "第1题" in sp.rule_panel.rule_list.item(0).text()
    )
    assert sp.get_dimension_groups() == ["体验"] and sp.stack.currentWidget() is sp.dimension_panel

    presenter.apply_config(
        RuntimeConfig(
            question_entries=[QuestionEntry("single", [1, 1], question_num=1, dimension="A")],
            questions_info=[SurveyQuestionMeta(num=1, title="Q1", type_code="3", options=2)],
            dimension_groups=["A", "B"],
        )
    )
    changes: list = []
    presenter.state.configChanged.connect(lambda _cfg, changed: changes.append(changed))
    sp.dimension_panel._apply_entries_to_dimension([0], "B")
    assert presenter.state.snapshot().question_entries[0].dimension == "B"
    assert presenter.reverse_fill_page._question_entries[0].dimension == "B"
    assert any("question_entries" in c for c in changes)

    def edit(entries, _info, _title):
        assert entries[0].dimension == "B"
        entries[0].custom_weights = [9.0, 1.0]
        return True

    monkeypatch.setattr(presenter.dashboard, "run_question_wizard", edit)
    presenter.open_reverse_fill_wizard([1])
    cfg = presenter.state.snapshot()
    assert cfg.question_entries[0].custom_weights == [9.0, 1.0]
    assert cfg.question_entries[0].dimension == "B" and cfg.dimension_groups == ["A", "B"]

    presenter.on_survey_snapshot_changed(
        dict(
            phase="ready",
            url=cfg.url,
            survey_title=cfg.survey_title,
            questions_info=cfg.questions_info,
            question_entries=cfg.question_entries,
        )
    )
    assert presenter.state.snapshot().dimension_groups == ["A", "B"]


def test_workbench_syncs_random_ip_state_and_user_edits(monkeypatch, qtbot, tmp_path) -> None:
    presenter, controller, _ = make_workbench_presenter(monkeypatch, qtbot)
    presenter.apply_config(RuntimeConfig(random_ip_enabled=True))
    panel = presenter.dashboard.run_setup_panel
    assert panel.random_ip_switch.isChecked() and controller.random_ip_toggle_requests == []

    controller.state["random_ip_enabled"] = False
    controller.runtimeSnapshotChanged.emit(controller.get_runtime_snapshot())
    qtbot.waitUntil(lambda: not panel.random_ip_switch.isChecked())
    assert presenter.state.snapshot().random_ip_enabled is False

    presenter.dashboard.url_edit.setText("https://www.wjx.cn/vm/draft.aspx")
    panel.target_spin.setValue(8)
    panel.thread_card.slider.setValue(3)
    source = tmp_path / "source.xlsx"
    source.write_bytes(b"placeholder")
    presenter.reverse_fill_page._apply_excel_source_path(str(source))
    _commit_edit(panel.ai_section.ai_model_edit, "draft-model")

    expected: dict[str, object] = dict(
        url="https://www.wjx.cn/vm/draft.aspx",
        target=8,
        threads=3,
        reverse_fill_source_path=str(source),
        reverse_fill_threads=3,
        ai_model="draft-model",
    )
    saved = presenter.build_current_config_snapshot()
    for cfg in (saved, presenter.run_coordinator.build_config()):
        assert_attrs(cfg, expected)
    assert presenter.reverse_fill_page.url_edit.text() == saved.url


@pytest.mark.parametrize("enable_succeeded", [True, False])
def test_random_ip_switch_waits_for_balance(monkeypatch, qtbot, enable_succeeded) -> None:
    presenter, controller, _ = make_workbench_presenter(monkeypatch, qtbot)
    card = presenter.dashboard.run_setup_panel.random_ip_card
    read_snap, quota_state = (
        controller.get_runtime_snapshot,
        {"loading": False, "loading_message": ""},
    )

    def snapshot():
        return {**read_snap(), "random_ip": dict(quota_state)}

    def request_toggle(enabled):
        controller.random_ip_toggle_requests.append(enabled)
        quota_state.update(loading=True, loading_message="正在连接随机 IP 账户")
        controller.runtimeSnapshotChanged.emit(snapshot())
        return True

    monkeypatch.setattr(controller, "get_runtime_snapshot", snapshot)
    monkeypatch.setattr(controller, "request_toggle_random_ip", request_toggle)

    card.switchButton.setChecked(True)
    assert not controller.random_ip_toggle_requests
    assert not card.modeSelector.currentRouteKey()
    card.modeSelector.setCurrentItem("paid")
    assert not card.switchButton.isEnabled() and not card.loadingRing.isHidden()
    assert card.loadingRing.property("surveycontroller_active")

    quota_state["loading_message"] = "正在同步服务端额度"
    controller.runtimeSnapshotChanged.emit(snapshot())
    QApplication.processEvents()
    assert not card.switchButton.isEnabled()

    controller.state["random_ip_enabled"] = enable_succeeded
    quota_state.update(loading=False, loading_message="")
    controller.runtimeSnapshotChanged.emit(snapshot())
    qtbot.waitUntil(card.switchButton.isEnabled)
    assert card.loadingRing.isHidden() and not card.loadingRing.property("surveycontroller_active")
    assert card.switchButton.isChecked() and not card.paid.isHidden()
    assert controller.random_ip_toggle_requests == [True]
    assert presenter.dashboard.run_setup_panel.start_btn.isEnabled() is enable_succeeded
    assert presenter.state.snapshot().random_ip_enabled is enable_succeeded


def test_standard_mode_detaches_excel_on_save_and_restart(monkeypatch, qtbot, tmp_path) -> None:
    presenter, controller, _ = make_workbench_presenter(monkeypatch, qtbot)
    started: list[RuntimeConfig] = []
    monkeypatch.setattr(controller, "start_run", started.append, raising=False)
    presenter.apply_config(
        RuntimeConfig(
            url="https://www.wjx.cn/vm/demo.aspx",
            survey_provider="wjx",
            reverse_fill_enabled=True,
            reverse_fill_source_path=str(tmp_path / "old.xlsx"),
            question_entries=[QuestionEntry("single", [1, 1], question_num=1)],
            questions_info=[
                SurveyQuestionMeta(num=1, title="单选题", type_code="3", option_texts=["甲", "乙"])
            ],
        )
    )
    dashboard = presenter.dashboard
    dashboard.navigate_to_step("questions")
    assert dashboard.current_fill_mode() == "reverse_fill"
    dashboard.mode_segmented.widget("standard").click()
    saved = presenter.build_current_config_snapshot()
    assert not saved.reverse_fill_enabled
    assert saved.reverse_fill_source_path == ""
    assert not presenter.reverse_fill_page._has_excel_source_path()
    presenter.apply_config(saved)
    assert dashboard.current_fill_mode() == "standard"
    dashboard._on_start_clicked()
    assert len(started) == 1
    assert not started[0].reverse_fill_enabled
    assert started[0].reverse_fill_source_path == ""


def test_excel_reverse_fill_proceeds_through_run_setup(monkeypatch, qtbot, tmp_path) -> None:
    source = tmp_path / "sample.xlsx"
    wb = Workbook()
    sheet = wb.active
    assert sheet is not None
    for row in (["序号", "1、单选题"], [1, 1], [2, 2]):
        sheet.append(row)
    wb.save(source)
    wb.close()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a: (str(source), ""))

    presenter, controller, _ = make_workbench_presenter(monkeypatch, qtbot)
    started: list[RuntimeConfig] = []
    monkeypatch.setattr(controller, "start_run", started.append, raising=False)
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
    ws = presenter.reverse_fill_page.workspace_panel
    assert not ws.start_btn.isEnabled()

    with ThreadPoolExecutor(max_workers=1) as ex:
        monkeypatch.setattr(
            controller, "submit_ui_task", lambda _l, t: ex.submit(asyncio.run, t()), raising=False
        )
        ws.select_file_btn.click()
        qtbot.waitUntil(ws.start_btn.isEnabled)

    assert ws.hero_metric_label.text() == "2 份" and ws.start_btn.text() == "下一步"
    ws.start_btn.click()
    assert not started and dashboard.current_step() == "run_setup"
    panel = dashboard.run_setup_panel
    assert not panel.target_spin.isEnabled() and panel.target_spin.value() == 2

    panel.thread_card.slider.setValue(3)
    panel.start_btn.click()
    assert dashboard.current_step() == "execution" and len(started) == 1
    assert_attrs(started[0], dict(reverse_fill_enabled=True, target=2, threads=3))


def test_switching_to_custom_proxy_source_syncs_backend_policy_and_revalidates_official(
    monkeypatch, qtbot
) -> None:
    import software.network.proxy.policy.source as proxy_policy
    import software.ui.pages.workbench.runtime_panel.random_ip_card as random_ip_card

    patch_workbench_dependencies(monkeypatch)
    monkeypatch.setattr(
        random_ip_card, "apply_proxy_source_settings", proxy_policy.apply_proxy_source_settings
    )
    monkeypatch.setattr(proxy_policy, "_current_proxy_source", "default")
    monkeypatch.setattr(proxy_policy, "_proxy_api_url_override", None)

    proxy, engine, official_checks, pending = FakeProxy(), FakeEngine(), [], []

    async def reject_official():
        official_checks.append(True)
        raise ProxyAuthenticationError("not_authenticated")

    def submit_toggle(name, operation):
        assert name == "toggle_random_ip"
        fut = Future()
        pending.append((operation, fut))
        return fut

    monkeypatch.setattr(proxy, "is_custom_api_active", proxy_policy.is_custom_proxy_api_active)
    monkeypatch.setattr(proxy, "ensure_authenticated_session", reject_official)
    monkeypatch.setattr(engine, "submit_ui_task", submit_toggle)

    with _run_controller(engine=engine, proxy=proxy) as controller:
        presenter, _, _ = make_workbench_presenter(
            monkeypatch, qtbot, controller=controller, patch=False
        )
        panel = presenter.dashboard.run_setup_panel
        card = panel.random_ip_card

        card.switchButton.setChecked(True)
        card.modeSelector.setCurrentItem("custom")
        assert (
            proxy_policy.get_proxy_source() == "custom"
            and proxy_policy.is_custom_proxy_api_active()
        )

        _commit_edit(card.customApiEdit, "not-a-valid-url")
        assert (
            proxy_policy.get_custom_proxy_api_override() == ""
            and proxy_policy.is_custom_proxy_api_active()
        )

        api_url = "https://proxy.example.test/get?format=json"
        _commit_edit(card.customApiEdit, api_url)
        assert proxy_policy.get_custom_proxy_api_override() == api_url

        op, fut = pending.pop(0)
        fut.set_result(asyncio.run(op()))
        qtbot.waitUntil(lambda: card.switchButton.isChecked() and card.switchButton.isEnabled())
        assert official_checks == []

        card.modeSelector.setCurrentItem("paid")
        assert proxy_policy.get_proxy_source() == "default"
        assert not card.proxyCombo.isEnabled() and not panel.start_btn.isEnabled()
        op, fut = pending.pop(0)
        fut.set_result(asyncio.run(op()))
        qtbot.waitUntil(card.proxyCombo.isEnabled)
        assert official_checks == [True] and card.switchButton.isChecked()
        assert not panel.start_btn.isEnabled() and not presenter.state.snapshot().random_ip_enabled

        presenter.apply_config(RuntimeConfig(proxy_source="custom", custom_proxy_api=api_url))
        assert (
            card.modeSelector.currentRouteKey() == "custom"
            and proxy_policy.get_proxy_source() == "custom"
        )
        assert proxy_policy.get_custom_proxy_api_override() == api_url and not pending
