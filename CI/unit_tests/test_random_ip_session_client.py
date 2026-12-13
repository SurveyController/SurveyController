from __future__ import annotations

import pytest

from CI.unit_tests._test_helpers import FakeJsonResponse
from software.network.proxy.session import client
from software.network.proxy.session.models import RandomIPAuthError, RandomIPSession


def test_preview_response_helpers_and_error_payload_cover_masking_and_headers() -> None:
    preview = client._preview_text(
        '{"access_token":"abc","password":"xyz","Authorization: Bearer secret"}\nnext', limit=120
    )
    assert all(s in preview for s in ("***", "\\n", "next"))
    resp = FakeJsonResponse(
        {"detail": "busy", "retry_after_seconds": "9"},
        status_code=429,
        headers={"content-type": "application/json", "Retry-After": "3", "CF-RAY": "ray-1"},
        text="body",
    )
    assert client._response_content_type(resp) == "application/json"
    assert client._response_header_value(resp, "CF-RAY") == "ray-1"
    assert client._response_body_preview(resp) == "body"
    err = client._extract_error_payload(resp)
    assert (err.detail, err.status_code, err.retry_after_seconds) == ("busy", 429, 9)
    assert (
        client._extract_error_payload(
            FakeJsonResponse(ValueError("bad json"), status_code=503)
        ).detail
        == "http_503"
    )


@pytest.mark.asyncio
async def test_apost_json_wraps_network_errors(monkeypatch) -> None:
    monkeypatch.setattr(client, "_build_headers", lambda: {"X-Test": "1"})

    async def _apost(url, **kw):
        return (url, kw)

    monkeypatch.setattr(client.http_client, "apost", _apost)
    assert await client._apost_json(
        "https://api.test/y", json_body={"b": 2}, request_timeout=13
    ) == (
        "https://api.test/y",
        {"json": {"b": 2}, "headers": {"X-Test": "1"}, "timeout": 13},
    )

    class EmptyNetworkError(Exception):
        def __str__(self) -> str:
            return ""

    async def fail_post(*_a, **_kw):
        raise EmptyNetworkError()

    monkeypatch.setattr(client.http_client, "apost", fail_post)
    with pytest.raises(RandomIPAuthError, match="network_error:EmptyNetworkError"):
        await client._apost_json("https://api.test/empty-fail", json_body={})


def test_parse_extract_payloads_cover_success_and_invalid_paths(monkeypatch) -> None:
    logged: list[str] = []
    monkeypatch.setattr(client, "_log_extract_proxy_issue", lambda msg, **_kw: logged.append(msg))
    monkeypatch.setattr(
        "software.network.proxy.session.auth._apply_quota_payload",
        lambda data, **_kw: RandomIPSession(
            user_id=9,
            remaining_quota=float(data.get("remaining_quota", 4)),
            total_quota=float(data.get("total_quota", 10)),
            used_quota=float(data.get("used_quota", 6)),
            quota_known=True,
        ),
    )
    item = client._parse_single_extract_payload(
        {
            "host": "1.1.1.1",
            "port": 8000,
            "account": "u",
            "password": "p",
            "expire_at": "2099",
            "quota_cost": "1.5",
            "remaining_quota": 8,
            "total_quota": 10,
            "used_quota": 2,
            "provider": "IDIOT",
        },
        request_body={"num": 1},
        attempt=1,
        response=FakeJsonResponse(),
    )
    assert item == {
        "host": "1.1.1.1",
        "port": 8000,
        "account": "u",
        "password": "p",
        "expire_at": "2099",
        "quota_cost": 1.5,
        "remaining_quota": 8.0,
        "total_quota": 10.0,
        "used_quota": 2.0,
        "provider": "idiot",
    }
    batch = client._parse_batch_extract_payload(
        {
            "items": [
                {"host": "1.1.1.1", "port": 8000, "account": "u", "password": "p"},
                {"host": "", "port": 0, "account": "", "password": ""},
            ],
            "returned_count": 9,
            "requested_count": 3,
            "quota_cost_total": "4.5",
            "provider": "default",
        },
        request_body={"num": 2},
        attempt=2,
        response=FakeJsonResponse(),
    )
    assert batch == {
        "items": [
            {"host": "1.1.1.1", "port": 8000, "account": "u", "password": "p", "expire_at": ""}
        ],
        "requested_count": 3,
        "returned_count": 1,
        "remaining_quota": 4.0,
        "total_quota": 10.0,
        "used_quota": 6.0,
        "quota_cost_total": 4.5,
        "provider": "default",
    }
    with pytest.raises(RandomIPAuthError, match="invalid_response"):
        client._parse_single_extract_payload(
            {}, request_body={}, attempt=1, response=FakeJsonResponse()
        )
    with pytest.raises(RandomIPAuthError, match="invalid_response"):
        client._parse_batch_extract_payload(
            {"items": []}, request_body={}, attempt=1, response=FakeJsonResponse()
        )
    assert logged == [
        "随机IP提取响应缺少 host/port/account/password",
        "随机IP批量提取响应中无有效 IP",
    ]
