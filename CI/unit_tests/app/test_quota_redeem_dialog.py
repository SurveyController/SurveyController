from __future__ import annotations

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

import software.ui.dialogs.quota_redeem as quota_redeem
from software.ui.helpers.proxy_access import RandomIPAuthError


class _FakeInfoBar:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def warning(self, *args, **kwargs) -> None:
        self.calls.append(("warning", args, kwargs))

    def success(self, *args, **kwargs) -> None:
        self.calls.append(("success", args, kwargs))

    def error(self, *args, **kwargs) -> None:
        self.calls.append(("error", args, kwargs))


class _FakeLineEdit:
    def __init__(self, text: str = "") -> None:
        self._text = text

    def text(self) -> str:
        return self._text

    def clear(self) -> None:
        self._text = ""


class _FakeLabel:
    def __init__(self) -> None:
        self.value = ""
        self.style = ""

    def setText(self, text: str) -> None:
        self.value = str(text)

    def text(self) -> str:
        return self.value

    def setStyleSheet(self, style: str) -> None:
        self.style = str(style)


class _FakeSignal:
    def __init__(self) -> None:
        self.emitted: list[tuple[object, ...]] = []

    def emit(self, *values: object) -> None:
        self.emitted.append(values)


class _FakeMessageBox:
    next_exec_result = False

    def __init__(self, title: str, content: str, parent) -> None:
        self.title = title
        self.content = content
        self.parent = parent
        self.yesButton = SimpleNamespace(setText=lambda _text: None)
        self.cancelButton = SimpleNamespace(setText=lambda _text: None)

    def exec(self) -> bool:
        return bool(self.next_exec_result)


class _FakeDialog:
    validate = quota_redeem.QuotaRedeemDialog.validate
    eventFilter = quota_redeem.QuotaRedeemDialog.eventFilter
    _refresh_account_hint = quota_redeem.QuotaRedeemDialog._refresh_account_hint
    _apply_account_hint_style = quota_redeem.QuotaRedeemDialog._apply_account_hint_style
    _on_redeem_finished = quota_redeem.QuotaRedeemDialog._on_redeem_finished

    def __init__(self, *, card_code: str = "") -> None:
        self._redeeming = False
        self.cardCodeEdit = _FakeLineEdit(card_code)
        self.accountHintLabel = _FakeLabel()
        self.pending_warning_calls = 0
        self.layout_calls = 0
        self.set_redeeming_calls: list[bool] = []
        self.accept_calls = 0
        self.yesButton = object()
        self._redeemFinished = _FakeSignal()
        self._submit_async_task = lambda *_args: Future()

    def _show_pending_warning(self) -> None:
        self.pending_warning_calls += 1

    def _set_redeeming(self, redeeming: bool) -> None:
        self._redeeming = bool(redeeming)
        self.set_redeeming_calls.append(bool(redeeming))

    def _layout_yes_button_spinner(self) -> None:
        self.layout_calls += 1

    def accept(self) -> None:
        self.accept_calls += 1


class QuotaRedeemDialogTests:
    def test_first_redemption_submits_without_requiring_an_old_account(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dialog = _FakeDialog(card_code="a" * 16)
        info_bar = _FakeInfoBar()
        monkeypatch.setattr(quota_redeem, "InfoBar", info_bar)
        monkeypatch.setattr(quota_redeem, "has_authenticated_session", lambda: False)
        monkeypatch.setattr(quota_redeem, "get_session_snapshot", lambda: {})
        monkeypatch.setattr(quota_redeem, "MessageBox", _FakeMessageBox)
        monkeypatch.setattr(_FakeMessageBox, "next_exec_result", True)
        redeemed = []

        async def redeem(card_code):
            redeemed.append(card_code)
            return {"redeemed": True, "card_quota": 400}

        def submit(_name, factory):
            future = Future()
            future.set_result(asyncio.run(factory()))
            return future

        monkeypatch.setattr(quota_redeem, "redeem_card_async", redeem)
        dialog._submit_async_task = submit

        assert dialog.validate() is False
        assert redeemed == ["a" * 16]
        assert dialog._redeemFinished.emitted == [(True, {"redeemed": True, "card_quota": 400})]
        assert info_bar.calls == []

    def test_redeem_success_shows_success_and_clears_input(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dialog = _FakeDialog(card_code="a" * 16)
        info_bar = _FakeInfoBar()
        monkeypatch.setattr(quota_redeem, "InfoBar", info_bar)
        monkeypatch.setattr(quota_redeem, "has_authenticated_session", lambda: True)
        monkeypatch.setattr(quota_redeem, "get_session_snapshot", lambda: {"user_id": 7})
        monkeypatch.setattr(quota_redeem.QTimer, "singleShot", lambda _ms, callback: callback())

        dialog._on_redeem_finished(
            True,
            {"card_quota": 5, "remaining_quota": 8, "total_quota": 10},
        )

        assert dialog.set_redeeming_calls == [False]
        assert info_bar.calls[0][0] == "success"
        assert info_bar.calls[0][1][1] == "兑换成功，已到账 5！"
        assert dialog.cardCodeEdit.text() == ""
        assert dialog.accept_calls == 1

    def test_redeem_auth_error_maps_to_readable_message(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dialog = _FakeDialog()
        info_bar = _FakeInfoBar()
        monkeypatch.setattr(quota_redeem, "InfoBar", info_bar)
        monkeypatch.setattr(quota_redeem, "has_authenticated_session", lambda: True)
        monkeypatch.setattr(quota_redeem, "get_session_snapshot", lambda: {"user_id": 7})
        monkeypatch.setattr(quota_redeem, "format_random_ip_error", lambda exc: f"raw:{exc}")

        dialog._on_redeem_finished(
            False,
            RandomIPAuthError("redeem_card_not_found"),
        )

        assert dialog.set_redeeming_calls == [False]
        assert info_bar.calls[0][0] == "error"
        assert info_bar.calls[0][1][1] == "该卡密不存在，请检查是否输错"
