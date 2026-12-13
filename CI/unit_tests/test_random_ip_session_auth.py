from __future__ import annotations

import asyncio

import pytest

from CI.unit_tests._test_helpers import (
    FakeJsonResponse,
    FakeSettings,
    patch_auth_storage,
    reset_auth_state,
)
from software.network.proxy.session import auth, client
from software.network.proxy.session.models import RandomIPAuthError, RandomIPSession


def _redeem_payload(token: str, *, redeemed: bool = True) -> FakeJsonResponse:
    return FakeJsonResponse(
        {
            "user_id": 73,
            "access_token": token,
            "token_type": "Bearer",
            "redeemed": redeemed,
            "card_quota": 400,
            "remaining_quota": 400,
            "total_quota": 400,
            "detail": "redeem_card_redeemed",
        }
    )


@pytest.fixture(autouse=True)
def isolate_random_ip_auth_storage(monkeypatch: pytest.MonkeyPatch):
    settings, _, _ = patch_auth_storage(monkeypatch)
    reset_auth_state(RandomIPSession(), loaded=False)
    yield settings
    reset_auth_state(RandomIPSession(), loaded=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("stale_user_id", [0, 38852])
async def test_first_redemption_activates_without_an_existing_account(monkeypatch, stale_user_id):
    reset_auth_state(RandomIPSession(device_id="new-device", user_id=stale_user_id))
    requests = []

    async def post(url, *, json_body, headers):
        requests.append((url, json_body, headers))
        if url == auth.AUTH_TRIAL_ENDPOINT:
            return FakeJsonResponse({"detail": "invalid_user_id"}, 401)
        assert url == auth.CARD_REDEEM_ENDPOINT
        token = json_body["activation_token"]
        assert len(token) == 64 and auth.store.load_activation_token() == token
        assert headers["X-Device-ID"] == "new-device" and "Authorization" not in headers
        return _redeem_payload(token)

    monkeypatch.setattr(auth, "_apost_json", post)
    result = await auth.redeem_card_async("a" * 16)
    assert result["redeemed"] is True and result["remaining_quota"] == 400
    assert auth.get_session_snapshot()["user_id"] == 73 and auth.has_authenticated_session()
    assert (
        auth.store.load_access_token() == auth._session.access_token
        and auth.store.load_activation_token() == ""
    )
    assert len(requests) == (2 if stale_user_id else 1)


@pytest.mark.asyncio
async def test_activation_recovers_after_lost_response_and_client_restart(monkeypatch):
    reset_auth_state(RandomIPSession(device_id="new-device"))
    attempted = []

    async def post(_url, *, json_body, **_kw):
        token = json_body["activation_token"]
        attempted.append(token)
        if len(attempted) == 1:
            raise RandomIPAuthError("network_error:response_lost")
        return _redeem_payload(token, redeemed=False)

    monkeypatch.setattr(auth, "_apost_json", post)
    with pytest.raises(RandomIPAuthError, match="response_lost"):
        await auth.redeem_card_async("a" * 16)
    reset_auth_state(RandomIPSession(device_id="new-device"))
    recovered = await auth.redeem_card_async("a" * 16)
    assert (
        recovered["redeemed"] is False
        and attempted[0] == attempted[1]
        and auth.has_authenticated_session()
    )


@pytest.mark.asyncio
async def test_activation_does_not_spend_a_card_before_recovery_credential_is_saved(monkeypatch):
    reset_auth_state(RandomIPSession(device_id="new-device"))
    monkeypatch.setattr(
        auth.store,
        "persist_activation_token",
        lambda _t: (_ for _ in ()).throw(RandomIPAuthError("session_persist_failed:token")),
    )
    monkeypatch.setattr(
        auth, "_apost_json", lambda *_a, **_kw: pytest.fail("redemption must not reach the server")
    )
    with pytest.raises(RandomIPAuthError, match="session_persist_failed"):
        await auth.redeem_card_async("a" * 16)
    assert not auth.has_authenticated_session()


@pytest.mark.asyncio
async def test_activation_keeps_recovery_credential_when_session_save_fails(monkeypatch):
    reset_auth_state(RandomIPSession(device_id="new-device"))
    tokens, orig_set = [], auth._set_session

    async def post(_url, *, json_body, **_kw):
        tokens.append(json_body["activation_token"])
        return _redeem_payload(tokens[-1], redeemed=len(tokens) == 1)

    monkeypatch.setattr(auth, "_apost_json", post)
    monkeypatch.setattr(
        auth,
        "_set_session",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            RandomIPAuthError("session_persist_failed:settings.user_id")
        ),
    )
    with pytest.raises(RandomIPAuthError, match="session_persist_failed"):
        await auth.redeem_card_async("a" * 16)
    assert auth.store.load_activation_token() == tokens[0]
    monkeypatch.setattr(auth, "_set_session", orig_set)
    assert (await auth.redeem_card_async("a" * 16))["redeemed"] is False and tokens[0] == tokens[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "detail", ["device_banned", "user_banned", "device_not_bound", "network_error:timeout"]
)
async def test_old_account_errors_do_not_fall_back_to_new_activation(monkeypatch, detail):
    reset_auth_state(RandomIPSession(device_id="old-device", user_id=38852))

    async def post(url, **_kw):
        assert url == auth.AUTH_TRIAL_ENDPOINT
        raise RandomIPAuthError(detail)

    monkeypatch.setattr(auth, "_apost_json", post)
    with pytest.raises(RandomIPAuthError, match=detail):
        await auth.redeem_card_async("a" * 16)
    assert auth.get_session_snapshot()["user_id"] == 38852


@pytest.mark.asyncio
async def test_late_activation_response_cannot_replace_a_switched_account(monkeypatch):
    reset_auth_state(RandomIPSession(device_id="new-device"))
    started, finish = asyncio.Event(), asyncio.Event()

    async def post(_url, *, json_body, **_kw):
        started.set()
        await finish.wait()
        return _redeem_payload(json_body["activation_token"])

    monkeypatch.setattr(auth, "_apost_json", post)
    pending = asyncio.create_task(auth.redeem_card_async("a" * 16))
    await started.wait()
    auth._set_session(
        RandomIPSession(
            device_id="other-device",
            user_id=19,
            access_token="b" * 64,
            remaining_quota=10,
            total_quota=10,
            quota_known=True,
        )
    )
    expected = auth.get_session_snapshot()
    finish.set()
    with pytest.raises(RandomIPAuthError, match="session_changed"):
        await pending
    assert auth.get_session_snapshot() == expected and auth.store.load_activation_token()


def test_ensure_loaded_builds_or_keeps_device_id(patch_attrs) -> None:
    s1 = FakeSettings()
    s1.values = {
        auth._settings_key(k): v
        for k, v in [
            ("user_id", "12"),
            ("remaining_quota", "3"),
            ("total_quota", "10"),
            ("used_quota", "7"),
            ("quota_known", True),
        ]
    }
    auth._session_loaded = False
    patch_attrs(
        (auth, "_get_settings", lambda: s1),
        (auth, "build_stable_device_id", lambda: "sc-v2-generated-device"),
    )
    auth._ensure_loaded()
    assert (
        auth._session.device_id,
        auth._session.user_id,
        auth._session.remaining_quota,
        auth._session.total_quota,
        auth._session.used_quota,
    ) == ("sc-v2-generated-device", 12, 3.0, 10.0, 7.0)
    assert s1.values[auth._settings_key("device_id")] == "sc-v2-generated-device"

    s2 = FakeSettings()
    s2.values = {
        auth._settings_key("device_id"): "settings-device",
        auth._settings_key("user_id"): "38852",
    }
    auth._session_loaded = False
    patch_attrs(
        (auth, "_get_settings", lambda: s2),
        (auth, "build_stable_device_id", lambda: "sc-v2-should-not-be-used"),
    )
    auth._ensure_loaded()
    assert (auth._session.device_id, auth._session.user_id) == ("settings-device", 38852)


def test_set_and_clear_session_persists_and_cleans_settings(patch_attrs) -> None:
    settings = FakeSettings()
    reset_auth_state(RandomIPSession(device_id="old-device"))
    patch_attrs((auth, "_get_settings", lambda: settings))
    session = auth._set_session(
        RandomIPSession(
            device_id="device-2",
            user_id=9,
            access_token="a" * 64,
            remaining_quota=2,
            total_quota=5,
            used_quota=3,
            quota_known=True,
        ),
        verify_auth_persistence=True,
    )
    assert session.user_id == 9 and settings.values[auth._settings_key("user_id")] == 9
    assert (
        settings.values[auth._settings_key("remaining_quota")] == "2"
        and settings.values[auth._settings_key("device_id")] == "device-2"
    )
    snap = auth.get_session_snapshot()
    assert snap["authenticated"] is True and snap["remaining_quota"] == 2.0

    auth.clear_session(reason="unit")
    assert auth._session == RandomIPSession(device_id="device-2")
    assert auth._settings_key("user_id") in settings.removed and settings.synced >= 1


def test_extract_proxy_builds_request_body_and_parses_batch_payload(patch_attrs) -> None:
    reset_auth_state(
        RandomIPSession(
            device_id="device-5",
            user_id=33,
            access_token="a" * 64,
            total_quota=10,
            quota_known=True,
        )
    )
    posted: list[dict[str, object]] = []

    async def fake_post(_url: str, *, json_body, headers, request_timeout: float = 10):
        posted.append({"body": json_body, "headers": headers, "timeout": request_timeout})
        return FakeJsonResponse(
            {
                "provider": "default",
                "remaining_quota": 10,
                "total_quota": 10,
                "used_quota": 0,
                "items": [
                    {
                        "host": "8.8.8.8",
                        "port": 8000,
                        "account": "u",
                        "password": "p",
                        "expire_at": "2099-01-01T00:00:00+00:00",
                    }
                ],
            }
        )

    patch_attrs((auth, "_apost_json", fake_post))
    payload = asyncio.run(
        auth.extract_proxy_async(minute=3, pool="quality", area="110100", num=2, upstream="benefit")
    )
    assert posted == [
        {
            "body": {
                "user_id": 33,
                "minute": 3,
                "pool": "quality",
                "upstream": "benefit",
                "num": 2,
                "area": "110100",
            },
            "headers": {
                "Content-Type": "application/json",
                **client.DEFAULT_HTTP_HEADERS,
                "Authorization": f"Bearer {'a' * 64}",
            },
            "timeout": 12.0,
        }
    ]
    assert payload["items"][0]["host"] == "8.8.8.8"


def test_redeem_card_updates_quota_snapshot(patch_attrs) -> None:
    reset_auth_state(
        RandomIPSession(
            device_id="device-7",
            user_id=55,
            access_token="a" * 64,
            remaining_quota=1,
            total_quota=2,
            used_quota=1,
            quota_known=True,
        )
    )

    async def fake_redeem(_url: str, *, json_body, **_kw):
        assert json_body == {"card_code": "a" * 16}
        return FakeJsonResponse(
            {
                "redeemed": True,
                "card_quota": 400,
                "remaining_quota": 401,
                "total_quota": 402,
                "used_quota": 1,
                "detail": "redeem_card_redeemed",
            }
        )

    patch_attrs((auth, "_get_settings", lambda: FakeSettings()), (auth, "_apost_json", fake_redeem))
    result = asyncio.run(auth.redeem_card_async("a" * 16))
    assert (
        result["redeemed"],
        result["card_quota"],
        result["remaining_quota"],
        auth._session.total_quota,
    ) == (True, 400.0, 401.0, 402.0)
