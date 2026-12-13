from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from CI.unit_tests.app.test_workbench_pages_smoke import _FakeController, _patch_page_dependencies
from software.core.config.schema import RuntimeConfig
from software.network.proxy.api import provider
from software.network.proxy.policy import source
from software.ui.pages.workbench.dashboard.page import DashboardPage
from software.ui.pages.workbench.state import WorkbenchState
from software.ui.pages.workbench.strategy.page import QuestionStrategyPage


@pytest.fixture
def area_page(monkeypatch, qtbot):
    import software.ui.pages.workbench.runtime_panel.random_ip_card as module

    _patch_page_dependencies(monkeypatch)
    monkeypatch.setattr(source, "_current_proxy_source", "default")
    monkeypatch.setattr(source, "_proxy_area_code_override", None)
    monkeypatch.setattr(source, "_proxy_api_url_override", None)
    monkeypatch.setattr(module, "apply_proxy_area_code", source.apply_proxy_area_code)
    monkeypatch.setattr(module, "apply_proxy_source_settings", source.apply_proxy_source_settings)
    monkeypatch.setattr(module, "get_proxy_settings", source.get_proxy_settings)
    monkeypatch.setattr(
        module,
        "load_benefit_supported_areas",
        lambda: [
            {"code": "110000", "name": "北京", "cities": [{"code": "110100", "name": "北京"}]}
        ],
    )
    strategy = QuestionStrategyPage()
    page = DashboardPage(_FakeController(), WorkbenchState(), strategy)
    qtbot.addWidget(strategy)
    qtbot.addWidget(page)
    return page


@pytest.mark.parametrize("visible", [False, True])
async def test_loaded_area_reaches_proxy_request(area_page, monkeypatch, qtbot, visible):
    page = area_page
    card = page.run_setup_panel.random_ip_card
    page.show()
    if visible:
        page.open_run_setup_step("测试", 1)
        qtbot.waitUntil(card.areaRow.isVisible)
    else:
        assert not card.areaRow.isVisible()
    cfg = RuntimeConfig(random_ip_enabled=True, proxy_area_code="110100")
    page.workbench_state.apply_config(cfg)
    page.apply_config(page.workbench_state.snapshot())
    assert card.get_area_code() == "110100"
    assert page.workbench_state.snapshot().proxy_area_code == "110100"
    page.open_run_setup_step("测试", 1)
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
    cfg = RuntimeConfig(random_ip_enabled=True, proxy_source="benefit", proxy_area_code="110100")
    area_page.workbench_state.apply_config(cfg)
    area_page.apply_config(area_page.workbench_state.snapshot())
    assert card.get_area_code() == "110100"
    assert area_page.workbench_state.snapshot().proxy_area_code == "110100"
    card._on_benefit_prefetch_finished(success, "" if success else "offline")
    assert card.cityCombo.currentData() == "110100"
    assert card.get_area_code() == "110100"
    assert source.get_proxy_area_code() == "110100"
    assert area_page.workbench_state.snapshot().proxy_area_code == "110100"


def test_custom_source_does_not_apply_loaded_area(area_page):
    cfg = RuntimeConfig(
        random_ip_enabled=True,
        proxy_source="custom",
        custom_proxy_api="https://proxy.example.test/api",
        proxy_area_code="110100",
    )
    area_page.workbench_state.apply_config(cfg)
    area_page.apply_config(area_page.workbench_state.snapshot())
    assert area_page.run_setup_panel.random_ip_card.get_area_code() is None
    assert source.get_proxy_area_code() is None
