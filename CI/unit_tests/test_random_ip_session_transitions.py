from __future__ import annotations

import asyncio

import pytest

from CI.unit_tests._test_helpers import FakeJsonResponse, FakeSettings
from software.network.config import AUTH_SESSION_ENDPOINT
from software.network.proxy.session import auth
from software.network.proxy.session.models import RandomIPAuthError, RandomIPSession


@pytest.fixture
def session_settings(monkeypatch):
    settings = FakeSettings()
    monkeypatch.setattr(auth, "_get_settings", lambda: settings)
    monkeypatch.setattr(auth.store, "persist_access_token", lambda _t: None)
    monkeypatch.setattr(auth, "_session_loaded", True)
    monkeypatch.setattr(auth, "_session_revision", 0)
    monkeypatch.setattr(
        auth,
        "_session",
        RandomIPSession(
            device_id="unit-device",
            user_id=17,
            access_token="t" * 64,
            remaining_quota=1,
            total_quota=1,
            used_quota=0,
            quota_known=True,
        ),
    )
    return settings


@pytest.mark.asyncio
async def test_late_sync_does_not_restore_quota_consumed_by_extraction(
    session_settings, monkeypatch
):
    sync_started, finish_sync = asyncio.Event(), asyncio.Event()

    async def post(url, **_kw):
        if url == AUTH_SESSION_ENDPOINT:
            sync_started.set()
            await finish_sync.wait()
            return FakeJsonResponse(
                {"user_id": 17, "remaining_quota": 1, "total_quota": 1, "used_quota": 0}
            )
        return FakeJsonResponse(
            {
                "host": "1.1.1.1",
                "port": 8000,
                "account": "unit",
                "password": "unit",
                "remaining_quota": 0,
                "total_quota": 1,
                "used_quota": 1,
            }
        )

    monkeypatch.setattr(auth, "_apost_json", post)
    monkeypatch.setattr(auth, "_aget_json", post)
    sync_task = asyncio.create_task(auth.sync_quota_snapshot_from_server_async(emit_logs=False))
    await sync_started.wait()
    await auth.extract_proxy_async(minute=1, pool="quality", area=None)
    assert auth.is_quota_exhausted()
    finish_sync.set()
    snap = await sync_task
    assert (snap["used_quota"], snap["remaining_quota"]) == (1, 0) and auth.is_quota_exhausted()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["sync", "extract", "extract_batch", "redeem"])
@pytest.mark.parametrize("replacement_user_id", [0, 17, 23])
async def test_old_response_does_not_restore_or_overwrite_changed_session(
    session_settings, monkeypatch, operation, replacement_user_id
):
    request_started, finish_request = asyncio.Event(), asyncio.Event()
    item = {"host": "1.1.1.1", "port": 8000, "account": "unit", "password": "unit"}

    async def post(_url, **_kw):
        request_started.set()
        await finish_request.wait()
        return FakeJsonResponse(
            {
                "user_id": 17,
                "remaining_quota": 10,
                "total_quota": 10,
                "used_quota": 0,
                "redeemed": True,
                "items": [item],
                **item,
            }
        )

    monkeypatch.setattr(auth, "_apost_json", post)
    monkeypatch.setattr(auth, "_aget_json", post)
    ops = {
        "sync": lambda: auth.sync_quota_snapshot_from_server_async(emit_logs=False),
        "extract": lambda: auth.extract_proxy_async(minute=1, pool="quality", area=None),
        "extract_batch": lambda: auth.extract_proxy_async(
            minute=1, pool="quality", area=None, num=2
        ),
        "redeem": lambda: auth.redeem_card_async("a" * 16),
    }
    pending = asyncio.create_task(ops[operation]())
    await request_started.wait()
    if replacement_user_id:
        auth._set_session(
            RandomIPSession(
                device_id="unit-device",
                user_id=replacement_user_id,
                access_token="r" * 64,
                remaining_quota=3,
                total_quota=5,
                used_quota=2,
                quota_known=True,
            )
        )
    else:
        auth.clear_session(reason="unit")
    expected = auth.get_session_snapshot()
    finish_request.set()
    if replacement_user_id:
        await pending
    else:
        with pytest.raises(RandomIPAuthError, match="session_changed"):
            await pending
    assert auth.get_session_snapshot() == expected
