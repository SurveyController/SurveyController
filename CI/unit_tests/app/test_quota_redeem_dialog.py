from __future__ import annotations

import asyncio
from concurrent.futures import Future
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtWidgets import QWidget

import software.ui.dialogs.quota_redeem as quota_redeem
from CI.unit_tests.app._helpers import FakeInfoBar, FakeMessageBox
from software.ui.helpers.proxy_access import RandomIPAuthError


def _patch_env(monkeypatch: pytest.MonkeyPatch, *, authed: bool, session: dict) -> FakeInfoBar:
    info_bar = FakeInfoBar()
    monkeypatch.setattr(quota_redeem, "InfoBar", info_bar)
    monkeypatch.setattr(quota_redeem, "has_authenticated_session", lambda: authed)
    monkeypatch.setattr(quota_redeem, "get_session_snapshot", lambda: session)
    return info_bar


def test_quota_redeem_first_success_and_auth_error(monkeypatch: pytest.MonkeyPatch, qtbot) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    info_bar = _patch_env(monkeypatch, authed=False, session={})
    monkeypatch.setattr(quota_redeem, "MessageBox", FakeMessageBox)
    monkeypatch.setattr(FakeMessageBox, "next_exec_result", True)
    payload = {"redeemed": True, "card_quota": 5, "remaining_quota": 8, "total_quota": 10}
    redeem = AsyncMock(return_value=payload)
    monkeypatch.setattr(quota_redeem, "redeem_card_async", redeem)

    def submit(_name, factory):
        fut: Future[dict[str, str | float | bool]] = Future()
        fut.set_result(asyncio.run(factory()))
        return fut

    dialog = quota_redeem.QuotaRedeemDialog(host, submit_async_task=submit)
    dialog.cardCodeEdit.setText("a" * 16)
    accept = Mock()
    monkeypatch.setattr(dialog, "accept", accept)
    with qtbot.waitSignal(dialog._redeemFinished) as signal:
        assert dialog.validate() is False and info_bar.calls == []
    redeem.assert_awaited_once_with("a" * 16)
    assert signal.args == [True, payload]
    qtbot.waitUntil(lambda: accept.called)
    accept.assert_called_once_with()
    assert dialog.cardCodeEdit.isEnabled() and dialog.cardCodeEdit.text() == ""
    assert info_bar.calls[0][0] == "success" and info_bar.calls[0][1][1] == "兑换成功，已到账 5！"

    err_bar = _patch_env(monkeypatch, authed=True, session={"user_id": 7})
    monkeypatch.setattr(quota_redeem, "format_random_ip_error", lambda exc: f"raw:{exc}")
    err_dialog = quota_redeem.QuotaRedeemDialog(host, submit_async_task=submit)
    err_dialog._set_redeeming(True)
    err_dialog._on_redeem_finished(False, RandomIPAuthError("redeem_card_not_found"))
    assert err_dialog.cardCodeEdit.isEnabled() and err_bar.calls[0][0] == "error"
    assert err_bar.calls[0][1][1] == "该卡密不存在，请检查是否输错"


@pytest.mark.parametrize("redeem_only", [True, False])
def test_purchase_only_appears_in_standalone_quota_form(qtbot, monkeypatch, redeem_only):
    from qfluentwidgets import PushSettingCard

    _patch_env(monkeypatch, authed=False, session={})
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(800, 600)
    host.show()
    dialog = quota_redeem.QuotaRedeemDialog(
        host, submit_async_task=lambda *_: Future(), redeem_only=redeem_only
    )
    dialog.open()
    qtbot.waitUntil(dialog.cardCodeEdit.isVisible)
    assert dialog.cardCodeEdit.maxLength() == 16
    assert dialog.yesButton.text() == "立即兑换"
    assert len(dialog.findChildren(PushSettingCard)) == (0 if redeem_only else 1)
    assert (dialog.storeButton is None) is redeem_only
    dialog._set_redeeming(True)
    assert not dialog.cardCodeEdit.isEnabled()
    dialog._set_redeeming(False)
    assert dialog.cardCodeEdit.isEnabled()
    dialog.reject()
    qtbot.waitUntil(lambda: not dialog.isVisible())
