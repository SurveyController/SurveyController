from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from CI.unit_tests._test_helpers import FakeJsonResponse, patch_auth_storage, reset_auth_state
from software.network.proxy.session import auth, store
from software.network.proxy.session.models import RandomIPAuthError, RandomIPSession


def test_activation_credential_uses_secure_storage_and_keeps_access_token(monkeypatch):
    secrets = {"random_ip/access_token": "a" * 64}
    monkeypatch.setattr(store, "_token_store_supported", lambda: True)
    monkeypatch.setattr(
        store,
        "read_secret",
        lambda k: SimpleNamespace(
            status="ok" if k in secrets else "not_found", value=secrets.get(k, "")
        ),
    )
    monkeypatch.setattr(store, "set_secret", lambda k, v: secrets.__setitem__(k, v))
    monkeypatch.setattr(store, "delete_secret", lambda k: secrets.pop(k, None))
    store.persist_activation_token("b" * 64)
    assert store.load_activation_token() == "b" * 64
    store.persist_activation_token("")
    assert store.load_activation_token() == "" and store.load_access_token() == "a" * 64


@pytest.mark.parametrize(
    ("supported", "pattern"),
    [(True, "session_persist_failed:activation_token"), (False, "session_store_unavailable")],
)
def test_activation_credential_persistence_errors(monkeypatch, supported, pattern):
    monkeypatch.setattr(store, "_token_store_supported", lambda: supported)
    if supported:
        monkeypatch.setattr(store, "set_secret", lambda _k, _v: None)
        monkeypatch.setattr(store, "read_secret", lambda _k: SimpleNamespace(status="not_found"))
    with pytest.raises(RandomIPAuthError, match=pattern):
        store.persist_activation_token("a" * 64)


@pytest.fixture
def session_state(monkeypatch):
    settings, token, _ = patch_auth_storage(monkeypatch)
    reset_auth_state(RandomIPSession(device_id="legacy-device", user_id=19))
    yield settings, token
    reset_auth_state(RandomIPSession(), loaded=False)


@pytest.mark.asyncio
async def test_migrates_legacy_session_and_hides_token(session_state, monkeypatch):
    settings, token_storage = session_state
    calls = []

    async def post(url, **kw):
        calls.append((url, kw))
        return FakeJsonResponse(
            {
                "user_id": 19,
                "remaining_quota": 4,
                "total_quota": 10,
                "access_token": "a" * 64,
                "token_type": "Bearer",
            }
        )

    monkeypatch.setattr(auth, "_apost_json", post)
    session = await auth.ensure_authenticated_session_async()
    assert (
        session.access_token == "a" * 64
        and session.used_quota == 6
        and token_storage["value"] == "a" * 64
    )
    assert all("access_token" not in k for k in settings.values)
    assert (
        calls[0][1]["json_body"] == {"user_id": 19}
        and calls[0][1]["headers"]["X-Device-ID"] == "legacy-device"
    )
    snap = auth.get_session_snapshot()
    assert snap["authenticated"] is True and "access_token" not in snap

    reset_auth_state(RandomIPSession(), loaded=False)
    restored = await auth.ensure_authenticated_session_async()
    assert (
        restored.user_id,
        restored.device_id,
        restored.remaining_quota,
        restored.total_quota,
        restored.used_quota,
        restored.access_token,
    ) == (19, "legacy-device", 4, 10, 6, "a" * 64)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "quota_payload",
    [
        {"total_quota": 10},
        {"remaining_quota": 4},
        {"remaining_quota": "invalid", "total_quota": 10},
        {"remaining_quota": 4, "total_quota": "invalid"},
    ],
)
async def test_migration_rejects_incomplete_server_quota_without_persisting_token(
    session_state, monkeypatch, quota_payload
):
    _, token_storage = session_state

    async def post(_url, **_kw):
        return FakeJsonResponse(
            {"user_id": 19, "access_token": "a" * 64, "token_type": "Bearer", **quota_payload}
        )

    monkeypatch.setattr(auth, "_apost_json", post)
    with pytest.raises(RandomIPAuthError, match="invalid_response:quota_missing"):
        await auth.ensure_authenticated_session_async()
    assert token_storage["value"] == "" and auth.has_authenticated_session() is False


@pytest.mark.asyncio
async def test_missing_legacy_user_does_not_send_migration_request(session_state, monkeypatch):
    auth._session = RandomIPSession(device_id="device-without-account")
    monkeypatch.setattr(
        auth, "_apost_json", lambda *_a, **_kw: pytest.fail("no account must not be migrated")
    )
    with pytest.raises(RandomIPAuthError, match="not_authenticated"):
        await auth.ensure_authenticated_session_async()


def test_secure_store_failure_and_readback_rollback(session_state, monkeypatch):
    settings, _ = session_state
    settings.values[auth._settings_key("device_id")] = "legacy-device"
    settings.values[auth._settings_key("user_id")] = 19
    monkeypatch.setattr(
        auth.store,
        "load_access_token",
        lambda: (_ for _ in ()).throw(RandomIPAuthError("session_store_unavailable")),
    )
    auth._session_loaded = False
    with pytest.raises(RandomIPAuthError, match="session_store_unavailable"):
        auth._ensure_loaded()

    reset_auth_state(RandomIPSession(device_id="legacy-device", user_id=19))
    monkeypatch.setattr(
        auth.store,
        "persist_access_token",
        lambda _t: (_ for _ in ()).throw(RandomIPAuthError("session_persist_failed:access_token")),
    )
    candidate = RandomIPSession(
        device_id="legacy-device",
        user_id=19,
        access_token="d" * 64,
        remaining_quota=4,
        total_quota=10,
        used_quota=6,
        quota_known=True,
    )
    with pytest.raises(RandomIPAuthError, match="session_persist_failed"):
        auth._set_session(candidate, verify_auth_persistence=True)
    assert (
        auth.has_authenticated_session() is False and auth.get_session_snapshot()["user_id"] == 19
    )
    assert auth._settings_key("user_id") in settings.values


@pytest.mark.asyncio
async def test_concurrent_migration_uses_one_request(session_state, monkeypatch):
    started, finish, requests = asyncio.Event(), asyncio.Event(), 0

    async def post(_url, **_kw):
        nonlocal requests
        requests += 1
        started.set()
        await finish.wait()
        return FakeJsonResponse(
            {
                "user_id": 19,
                "remaining_quota": 4,
                "total_quota": 10,
                "access_token": "b" * 64,
                "token_type": "Bearer",
            }
        )

    monkeypatch.setattr(auth, "_apost_json", post)
    first = asyncio.create_task(auth.ensure_authenticated_session_async())
    await started.wait()
    second = asyncio.create_task(auth.ensure_authenticated_session_async())
    finish.set()
    await asyncio.gather(first, second)
    assert requests == 1


def test_invalid_token_and_quota_payload_parsing(session_state):
    session = RandomIPSession(device_id="device", user_id=19, access_token="c" * 64)
    auth._set_session(session)
    error = auth._response_error(FakeJsonResponse({"detail": "invalid_access_token"}, 401), session)
    assert isinstance(error, RandomIPAuthError) and auth.get_session_snapshot()["user_id"] == 19
    assert auth.has_authenticated_session() is False

    parsed = auth._parse_session_payload(
        {"user_id": 19, "remaining_quota": 4, "total_quota": 10, "used_quota": 3},
        device_id="device",
    )
    assert (parsed.remaining_quota, parsed.used_quota) == (4, 3)

    zero = auth._parse_session_payload(
        {"user_id": 19, "remaining_quota": 0, "total_quota": 0}, device_id="device"
    )
    assert zero.quota_known is True
    assert auth.is_quota_exhausted(
        {"authenticated": True, "remaining_quota": 0, "quota_known": True}
    )
