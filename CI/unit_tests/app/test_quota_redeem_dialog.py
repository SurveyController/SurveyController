from __future__ import annotations

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import software.ui.dialogs.quota_redeem as quota_redeem
from CI.unit_tests.app._helpers import FakeInfoBar, FakeMessageBox, FakeSignal
from software.ui.helpers.proxy_access import RandomIPAuthError


class _FakeDialog:
    validate = quota_redeem.QuotaRedeemDialog.validate
    eventFilter = quota_redeem.QuotaRedeemDialog.eventFilter
    _refresh_account_hint = quota_redeem.QuotaRedeemDialog._refresh_account_hint
    _apply_account_hint_style = quota_redeem.QuotaRedeemDialog._apply_account_hint_style
    _on_redeem_finished = quota_redeem.QuotaRedeemDialog._on_redeem_finished

    def __init__(self, *, card_code: str = "") -> None:
        self._redeeming = False
        self._code, self._hint = card_code, ""
        self.cardCodeEdit = SimpleNamespace(
            text=lambda: self._code, clear=lambda: setattr(self, "_code", "")
        )
        self.accountHintLabel = SimpleNamespace(
            text=lambda: self._hint,
            setText=lambda t: setattr(self, "_hint", str(t)),
            setStyleSheet=lambda _s: None,
        )
        self.accept_calls = 0
        self.set_redeeming_calls: list[bool] = []
        self.yesButton = object()
        self._redeemFinished = FakeSignal()
        self._submit_async_task = lambda *_a: Future()

    def _set_redeeming(self, redeeming: bool) -> None:
        self._redeeming = bool(redeeming)
        self.set_redeeming_calls.append(bool(redeeming))

    def accept(self) -> None:
        self.accept_calls += 1


def _patch_env(monkeypatch: pytest.MonkeyPatch, *, authed: bool, session: dict) -> FakeInfoBar:
    info_bar = FakeInfoBar()
    monkeypatch.setattr(quota_redeem, "InfoBar", info_bar)
    monkeypatch.setattr(quota_redeem, "has_authenticated_session", lambda: authed)
    monkeypatch.setattr(quota_redeem, "get_session_snapshot", lambda: session)
    return info_bar


def test_quota_redeem_first_success_and_auth_error(monkeypatch: pytest.MonkeyPatch) -> None:
    dialog = _FakeDialog(card_code="a" * 16)
    info_bar = _patch_env(monkeypatch, authed=False, session={})
    monkeypatch.setattr(quota_redeem, "MessageBox", FakeMessageBox)
    monkeypatch.setattr(FakeMessageBox, "next_exec_result", True)
    redeem = AsyncMock(return_value={"redeemed": True, "card_quota": 400})
    monkeypatch.setattr(quota_redeem, "redeem_card_async", redeem)

    def submit(_name, factory):
        fut: Future[object] = Future()
        fut.set_result(asyncio.run(factory()))
        return fut

    dialog._submit_async_task = submit
    assert dialog.validate() is False and info_bar.calls == []
    redeem.assert_awaited_once_with("a" * 16)
    assert dialog._redeemFinished.emitted == [(True, {"redeemed": True, "card_quota": 400})]

    ok_bar = _patch_env(monkeypatch, authed=True, session={"user_id": 7})
    monkeypatch.setattr(quota_redeem.QTimer, "singleShot", lambda _ms, cb: cb())
    dialog._on_redeem_finished(True, {"card_quota": 5, "remaining_quota": 8, "total_quota": 10})
    assert dialog.set_redeeming_calls[-1] is False and dialog.accept_calls == 1
    assert ok_bar.calls[0][0] == "success" and ok_bar.calls[0][1][1] == "兑换成功，已到账 5！"
    assert dialog.cardCodeEdit.text() == ""

    err_dialog = _FakeDialog()
    err_bar = _patch_env(monkeypatch, authed=True, session={"user_id": 7})
    monkeypatch.setattr(quota_redeem, "format_random_ip_error", lambda exc: f"raw:{exc}")
    err_dialog._on_redeem_finished(False, RandomIPAuthError("redeem_card_not_found"))
    assert err_dialog.set_redeeming_calls == [False] and err_bar.calls[0][0] == "error"
    assert err_bar.calls[0][1][1] == "该卡密不存在，请检查是否输错"


@pytest.mark.parametrize("redeem_only", [True, False])
def test_purchase_only_appears_in_standalone_quota_form(qtbot, monkeypatch, redeem_only):
    from PySide6.QtWidgets import QWidget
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
