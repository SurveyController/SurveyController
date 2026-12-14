from __future__ import annotations

from concurrent.futures import Future
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget

from CI.unit_tests.app._helpers import FakeWorkbenchController, patch_workbench_dependencies
from software.core.config.schema import RuntimeConfig
from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
from software.ui.pages.workbench.runtime_panel import random_ip_card
from software.ui.pages.workbench.state import WorkbenchState


class _SetupHost(QWidget):
    controller: FakeWorkbenchController
    workbench_state: WorkbenchState


@pytest.fixture
def setup(monkeypatch, qtbot):
    patch_workbench_dependencies(monkeypatch)
    host = _SetupHost()
    host.controller = controller = FakeWorkbenchController()
    host.workbench_state = WorkbenchState()
    quota = dict(
        authenticated=True,
        has_valid_user_id=True,
        quota_known=True,
        remaining_quota=650,
        total_quota=1000,
    )
    monkeypatch.setattr(controller, "get_random_ip_quota_snapshot", quota.copy, raising=False)
    panel = DashboardRunSetupPanel(host, host)
    host.resize(960, 860)
    panel.resize(host.size())
    qtbot.addWidget(host)
    host.show()
    return panel, panel.random_ip_card, controller, quota


def test_manual_choice_and_purchase_are_separate_actions(setup, monkeypatch, qtbot):
    panel, card, controller, quota = setup
    opened = Mock(return_value=True)
    monkeypatch.setattr(QDesktopServices, "openUrl", opened)
    assert not card.modeSelector.isVisible()
    card.setChecked(True)
    assert card.modeSelector.isVisible() and not card.modeSelector.currentRouteKey()
    assert not card.paid.isVisible() and not card.customApiRow.isVisible()
    assert not panel.start_btn.isEnabled() and not controller.random_ip_toggle_requests

    card.modeSelector.items["paid"].click()
    opened.assert_not_called()
    paid = card.paid
    assert paid.isVisible() and card.areaRow.isVisible() and not card.customApiRow.isVisible()
    assert (paid.balanceLabel.text(), paid.totalLabel.text(), paid.progress.value()) == (
        "650",
        "/ 1000",
        65,
    )
    assert panel.start_btn.isEnabled()
    qtbot.waitUntil(lambda: card.height() > card.card.height() + 200)
    width = paid.buyButton.width()
    for remaining in (180, 50, 0):
        quota["remaining_quota"] = remaining
        panel.apply_runtime_snapshot(controller.get_runtime_snapshot())
        assert paid.balanceLabel.text() == str(remaining)
        assert paid.progress.value() == remaining // 10
        assert paid.buyButton.isVisible() and paid.buyButton.width() == width
        assert paid.redeemButton.isVisible() and paid.redeemButton.isEnabled()
    assert card.isChecked() and not panel.start_btn.isEnabled()
    paid.buyButton.click()
    opened.assert_called_once()
    assert opened.call_args.args[0].toString() == "https://wzyp.cn/shop/surveycontroller"
    card.setChecked(False)
    assert not card.modeSelector.isVisible() and not paid.isVisible()
    assert panel.start_btn.isEnabled()
    card.setChecked(True)
    assert not card.modeSelector.currentRouteKey() and not paid.isVisible()


@pytest.mark.parametrize("accepted", [False, True])
def test_first_redemption_preserves_configuration_until_ready(setup, accepted):
    panel, card, controller, quota = setup
    quota.update(authenticated=False, has_valid_user_id=False)
    panel.apply_runtime_snapshot(controller.get_runtime_snapshot())
    result = Future()
    panel.window()._open_quota_redeem_dialog_async = Mock(return_value=result)
    card.setChecked(True)
    card.modeSelector.setCurrentItem("paid")
    assert card.paid.totalLabel.text() == "待兑换"
    assert not panel.start_btn.isEnabled() and not controller.random_ip_toggle_requests
    card.paid.redeemButton.click()
    panel.window()._open_quota_redeem_dialog_async.assert_called_once_with(redeem_only=True)
    if accepted:
        quota.update(authenticated=True, has_valid_user_id=True)
    result.set_result(accepted)
    assert card.isChecked() and card.paid.buyButton.isVisible()
    assert panel.start_btn.isEnabled() is accepted
    assert controller.random_ip_toggle_requests == ([True] if accepted else [])
    if accepted:
        assert card.paid.balanceLabel.text() == "650"


def test_custom_source_keeps_address_but_never_shows_paid_controls(setup, qtbot, monkeypatch):
    panel, card, controller, _ = setup
    tester = Mock(return_value=(True, "", []))
    monkeypatch.setattr(random_ip_card, "test_custom_proxy_api", tester)
    card.setChecked(True)
    card.modeSelector.setCurrentItem("custom")
    assert card.customApiRow.isVisible() and not card.areaRow.isVisible()
    assert not card.paid.isVisible() and not panel.start_btn.isEnabled()
    address = "https://sk-proxy.example.test/api"
    qtbot.keyClicks(card.customApiEdit, address)
    card.customApiEdit.editingFinished.emit()
    assert panel.dashboard.workbench_state.snapshot().custom_proxy_api == address
    assert panel.start_btn.isEnabled()
    card.testApiBtn.click()
    qtbot.waitUntil(lambda: card._test_thread is None)
    tester.assert_called_once_with(address)
    card.customApiEdit.setFocus()
    card.modeSelector.setCurrentItem("paid")
    assert controller.random_ip_toggle_requests == [True, True]
    qtbot.waitUntil(lambda: card.verticalScrollBar().value() == 0)
    card.modeSelector.setCurrentItem("custom")
    assert card.customApiEdit.text() == address
    panel.apply_config(
        RuntimeConfig(random_ip_enabled=True, proxy_source="custom", custom_proxy_api=address)
    )
    assert card.customApiRow.isVisible() and card.modeSelector.currentRouteKey() == "custom"


@pytest.mark.parametrize("entry", ["paste", "test", "finish"])
def test_ai_key_cleared_before_saving_or_testing(setup, qtbot, monkeypatch, entry, caplog):
    panel, card, _, _ = setup
    tester = Mock(return_value=(False, "不应发送", []))
    monkeypatch.setattr(random_ip_card, "test_custom_proxy_api", tester)
    card.setChecked(True)
    card.modeSelector.setCurrentItem("custom")
    edit = card.customApiEdit
    edit.insert("https://proxy.example.test/api/with/a/long/path")
    edit.editingFinished.emit()
    edit.selectAll()
    token = "sk-TEST-DO-NOT-SEND"
    if entry == "paste":
        edit.insert("https://" + token)
    elif entry == "test":
        edit.setText(token)
        card.testApiBtn.click()
    else:
        edit.setText("http://" + token)
        edit.editingFinished.emit()
    warning = card._key_warning
    assert warning is not None and warning.isVisible()
    assert not edit.text() and not edit.isUndoAvailable()
    assert not panel.dashboard.workbench_state.snapshot().custom_proxy_api
    assert not panel.start_btn.isEnabled() and not warning.yesButton.isEnabled()
    assert card._test_thread is None and token not in caplog.text
    tester.assert_not_called()
    qtbot.keyClick(warning, Qt.Key.Key_Escape)
    assert warning.isVisible()
    warning.readCheck.setChecked(True)
    assert not warning.yesButton.isEnabled()
    if entry == "paste":
        qtbot.waitUntil(warning.yesButton.isEnabled, timeout=4500)
    else:
        warning.timer.stop()
        while warning.remaining:
            warning._tick()
    warning.readCheck.setChecked(False)
    assert not warning.yesButton.isEnabled()
    warning.readCheck.setChecked(True)
    warning.yesButton.click()
    qtbot.waitUntil(lambda: card._key_warning is None)


def test_switching_from_custom_without_an_account_waits_for_disable(setup, monkeypatch):
    panel, card, controller, quota = setup
    quota.update(authenticated=False, has_valid_user_id=False)
    card.setChecked(True)
    card.modeSelector.setCurrentItem("custom")
    assert controller.state["random_ip_enabled"]
    disable = Mock(return_value=True)
    monkeypatch.setattr(controller, "request_toggle_random_ip", disable)
    card.modeSelector.setCurrentItem("paid")
    disable.assert_called_once_with(False)
    assert not panel.start_btn.isEnabled() and not card.modeSelector.isEnabled()
    controller.state["random_ip_enabled"] = False
    panel.apply_runtime_snapshot(controller.get_runtime_snapshot())
    assert not panel.start_btn.isEnabled() and card.isChecked()
    assert card.modeSelector.isEnabled() and card.paid.redeemButton.isVisible()
    card.setChecked(False)
    assert panel.start_btn.isEnabled() and not card.paid.isVisible()


def test_paid_controls_stay_aligned_while_switching_lines_and_quota(setup, monkeypatch, qtbot):
    from PySide6.QtCore import QAbstractAnimation, QPoint, QRect
    from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionButton
    from qfluentwidgets import CaptionLabel

    panel, card, controller, quota = setup
    monkeypatch.setattr(
        random_ip_card, "load_benefit_supported_areas", lambda force_refresh=False: []
    )
    card.setChecked(True)
    card.modeSelector.items["paid"].click()
    qtbot.waitUntil(lambda: card.height() > card.card.height() + 200)
    qtbot.waitUntil(lambda: card.expandAni.state() == QAbstractAnimation.State.Stopped)
    paid = card.paid
    controls = (
        card.modeSelector,
        paid.buyButton,
        paid.redeemButton,
        paid.lineCombo,
        card.provinceCombo,
        card.cityCombo,
    )

    def geometry():
        return [
            QRect(w.mapTo(panel, QPoint()), w.size())
            for w in (*controls, paid.progress, paid.totalLabel, card)
        ]

    initial = geometry()
    captions = sorted(paid.findChildren(CaptionLabel), key=lambda w: w.y())
    assert len(captions) == 3
    assert all(caption.x() == paid.progress.x() for caption in captions)
    assert len({caption.font().pixelSize() for caption in captions}) == 1
    assert captions[1].y() - captions[0].y() == captions[2].y() - captions[1].y()
    assert len({w.height() for w in controls}) == 1
    for control in (paid.buyButton, paid.redeemButton, paid.lineCombo):
        option = QStyleOptionButton()
        control.initStyleOption(option)
        contents = control.style().subElementRect(
            QStyle.SubElement.SE_PushButtonContents, option, control
        )
        assert contents.center().x() == control.rect().center().x()
    assert card.modeSelector.currentItem().height() == card.modeSelector.height()
    assert initial[4].bottom() == initial[5].bottom()
    assert len({initial[i].right() for i in (0, 1, 2, 3, 5)}) == 1
    for line, remaining in (("benefit", 650), ("default", 0), ("benefit", 180), ("default", 650)):
        paid.lineCombo.setCurrentIndex(paid.lineCombo.findData(line))
        qtbot.waitUntil(lambda: card._benefit_prefetch_thread is None)
        quota["remaining_quota"] = remaining
        panel.apply_runtime_snapshot(controller.get_runtime_snapshot())
        QApplication.processEvents()
        assert geometry() == initial
        assert all(caption.isVisible() for caption in captions)
