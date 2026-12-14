from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from CI.unit_tests.app._helpers import FakeWorkbenchController, patch_workbench_dependencies
from software.core.config.schema import RuntimeConfig
from software.network.proxy.api import provider
from software.network.proxy.policy import source
from software.ui.pages.workbench.dashboard.page import DashboardPage
from software.ui.pages.workbench.state import WorkbenchState
from software.ui.pages.workbench.strategy.page import QuestionStrategyPage


@pytest.fixture
def area_page(monkeypatch, qtbot):
    import software.ui.pages.workbench.runtime_panel.random_ip_card as module

    patch_workbench_dependencies(monkeypatch)
    monkeypatch.setattr(source, "_current_proxy_source", "default")
    monkeypatch.setattr(source, "_proxy_area_code_override", None)
    monkeypatch.setattr(source, "_proxy_api_url_override", None)
    monkeypatch.setattr(module, "apply_proxy_area_code", source.apply_proxy_area_code)
    monkeypatch.setattr(module, "apply_proxy_source_settings", source.apply_proxy_source_settings)
    monkeypatch.setattr(module, "get_proxy_settings", source.get_proxy_settings)
    areas = [{"code": "110000", "name": "北京", "cities": [{"code": "110100", "name": "北京"}]}]
    monkeypatch.setattr(module, "load_benefit_supported_areas", lambda: areas)
    strategy = QuestionStrategyPage()
    page = DashboardPage(FakeWorkbenchController(), WorkbenchState(), strategy)
    qtbot.addWidget(strategy)
    qtbot.addWidget(page)
    return page


@pytest.mark.parametrize("visible", [False, True])
async def test_loaded_area_reaches_proxy_request(area_page, monkeypatch, qtbot, visible):
    card = area_page.run_setup_panel.random_ip_card
    area_page.show()
    if visible:
        area_page.open_run_setup_step("测试", 1)
        qtbot.waitUntil(card.switchButton.isVisible)
    assert not card.areaRow.isVisible()
    area_page.workbench_state.apply_config(
        RuntimeConfig(random_ip_enabled=True, proxy_area_code="110100")
    )
    area_page.controller.sync_runtime_ui_state_from_config(area_page.workbench_state.snapshot())
    area_page.apply_config(area_page.workbench_state.snapshot())
    assert card.get_area_code() == "110100"
    assert area_page.workbench_state.snapshot().proxy_area_code == "110100"
    area_page.open_run_setup_step("测试", 1)
    qtbot.waitUntil(card.areaRow.isVisible)
    extract = AsyncMock(
        return_value={
            "provider": "default",
            "items": [
                {"host": "192.0.2.1", "port": 9000, "expire_at": "2099-01-01T00:00:00+00:00"}
            ],
        }
    )
    monkeypatch.setattr(provider, "extract_proxy_async", extract)
    assert len(await provider.fetch_proxy_batch_async()) == 1
    assert extract.await_args.kwargs["area"] == "110100"


@pytest.mark.parametrize("success", [False, True])
def test_benefit_area_survives_prefetch_after_config_load(area_page, monkeypatch, success):
    card = area_page.run_setup_panel.random_ip_card
    monkeypatch.setattr(
        card,
        "_start_benefit_area_prefetch",
        lambda: setattr(card, "_benefit_prefetch_running", True),
    )
    area_page.workbench_state.apply_config(
        RuntimeConfig(random_ip_enabled=True, proxy_source="benefit", proxy_area_code="110100")
    )
    area_page.apply_config(area_page.workbench_state.snapshot())
    assert card.get_area_code() == "110100"
    assert area_page.workbench_state.snapshot().proxy_area_code == "110100"
    card._on_benefit_prefetch_finished(success, "" if success else "offline")
    assert (
        card.cityCombo.currentData(),
        card.get_area_code(),
        source.get_proxy_area_code(),
        area_page.workbench_state.snapshot().proxy_area_code,
    ) == ("110100", "110100", "110100", "110100")


def test_custom_source_does_not_apply_loaded_area(area_page):
    area_page.workbench_state.apply_config(
        RuntimeConfig(
            random_ip_enabled=True,
            proxy_source="custom",
            custom_proxy_api="https://proxy.example.test/api",
            proxy_area_code="110100",
        )
    )
    area_page.apply_config(area_page.workbench_state.snapshot())
    assert area_page.run_setup_panel.random_ip_card.get_area_code() is None
    assert source.get_proxy_area_code() is None


@pytest.mark.parametrize("available", [True, False])
def test_paid_lines_restore_area_or_explain_change(area_page, monkeypatch, qtbot, available):
    import software.ui.pages.workbench.runtime_panel.random_ip_card as module

    areas = [{"code": "110000", "name": "北京市", "cities": [{"code": "110100", "name": "市辖区"}]}]
    monkeypatch.setattr(module, "load_supported_area_codes", lambda: ({"110100"}, True))
    monkeypatch.setattr(module, "load_area_codes", lambda supported_only: areas)
    monkeypatch.setattr(
        module,
        "load_benefit_supported_areas",
        lambda force_refresh=False: areas if available else [],
    )
    card = area_page.run_setup_panel.random_ip_card
    warnings = []
    monkeypatch.setattr(card, "_toast", lambda level, text: warnings.append((level, text)))
    card.setChecked(True)
    card.modeSelector.setCurrentItem("paid")
    card.provinceCombo.setCurrentIndex(card.provinceCombo.findData("110000"))
    assert card.get_area_code() == "110100"
    card.modeSelector.setCurrentItem("custom")
    assert card.get_area_code() is None
    card.modeSelector.setCurrentItem("paid")
    assert card.get_area_code() == "110100"
    card.proxyCombo.setCurrentIndex(card.proxyCombo.findData("benefit"))
    qtbot.waitUntil(lambda: card._benefit_prefetch_thread is None)
    assert card.proxyCombo.currentData() == "benefit"
    assert area_page.workbench_state.snapshot().proxy_source == "benefit"
    assert card.get_area_code() == ("110100" if available else "")
    assert area_page.workbench_state.snapshot().proxy_area_code == card.get_area_code()
    if available:
        assert not warnings
        card.provinceCombo.setCurrentIndex(0)
        card.provinceCombo.setCurrentIndex(card.provinceCombo.findData("110000"))
        assert card.cityCombo.currentText() == "市辖区" and card.get_area_code() == "110100"
    else:
        assert len(warnings) == 1 and "重新选择" in warnings[0][1]
