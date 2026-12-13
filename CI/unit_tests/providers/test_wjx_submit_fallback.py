from __future__ import annotations

import ssl
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from surveycore.providers.errors import SurveyProviderUnavailableAtRuntimeError

from CI.unit_tests.providers.http_runtime_fakes import setup_wjx_runtime_harness
from software.network.http import submission
from software.providers.contracts import SubmitProxyLease
from wjx.provider import http_runtime

_HTTPS = "https://v.wjx.cn/joinnew/processjq.ashx"
_HTTP = "http://v.wjx.cn/joinnew/processjq.ashx"
_PROXY = "http://proxy.example.test:8080"


@pytest.fixture
def submit_wjx(monkeypatch):
    config, state, _, _ = setup_wjx_runtime_harness(
        monkeypatch,
        page_html="<html></html>",
        random_proxy_ip_enabled=True,
    )
    config.url = "https://www.wjx.cn/vm/demo.aspx?private=value"

    async def submit(**kwargs):
        return await http_runtime.brush_wjx_http(config, state, proxy_address=_PROXY, **kwargs)

    return submit


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [httpx.ProxyError, httpx.ConnectTimeout, httpx.ConnectError])
async def test_falls_back_after_connection_failure_without_probe(
    monkeypatch, submit_wjx, error_type
) -> None:
    calls = []

    async def post(url, **kwargs):
        calls.append(("POST", url, kwargs))
        if url == _HTTPS:
            raise error_type("connection failed")
        return httpx.Response(200, text="success", request=httpx.Request("POST", url))

    async def unexpected(*_args, **_kwargs):
        pytest.fail("回落前不应发送探测请求")

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    monkeypatch.setattr(http_runtime.http_client, "arequest", unexpected)

    assert await submit_wjx()
    assert [(m, u) for m, u, _ in calls] == [("POST", _HTTPS), ("POST", _HTTP)]
    https, fallback = (kw for _, _, kw in calls)
    assert all(
        kw["proxies"] == _PROXY and kw["allow_redirects"] is False for kw in (https, fallback)
    )
    assert fallback["data"] == https["data"] == {"submitdata": "1$1", "sceneId": "q0hcfsca"}
    assert fallback["params"] == https["params"]
    assert fallback["headers"]["Origin"] == "http://v.wjx.cn"
    assert fallback["headers"]["Referer"] == "http://www.wjx.cn/vm/demo.aspx?private=value"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 426])
async def test_http_rejection_is_reported_without_another_post(
    monkeypatch, submit_wjx, status
) -> None:
    sent_urls = []

    async def post(url, **_kwargs):
        sent_urls.append(url)
        if url == _HTTPS:
            raise httpx.ProxyError("631 Internal Server Error")
        return httpx.Response(status, request=httpx.Request("POST", url))

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    with pytest.raises(httpx.HTTPStatusError) as error:
        await submit_wjx()
    assert error.value.response.status_code == status
    assert sent_urls == [_HTTPS, _HTTP]


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [httpx.ReadTimeout, httpx.RemoteProtocolError])
async def test_submission_uncertainty_does_not_fall_back(
    monkeypatch, submit_wjx, error_type
) -> None:
    requests = []

    async def post(url, **kwargs):
        assert url == _HTTPS
        requests.append((kwargs["proxies"], kwargs["data"], kwargs["params"]))
        raise error_type("response interrupted")

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    with pytest.raises(error_type):
        await submit_wjx()
    assert len(requests) == 4 and all(r == requests[0] for r in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize(("expiry", "attempts"), [(0, 1), (115, 2)])
async def test_submission_retries_share_original_proxy_expiry(
    monkeypatch, submit_wjx, expiry, attempts
) -> None:
    now, checkouts, proxies = 100, 0, []
    lease = SubmitProxyLease(address=_PROXY, expire_ts=expiry)

    async def acquire_proxy():
        nonlocal checkouts
        checkouts += 1
        return lease

    async def post(url, **kwargs):
        nonlocal now
        assert url == _HTTPS
        proxies.append(kwargs["proxies"])
        now += 10
        raise httpx.ReadTimeout("response interrupted")

    monkeypatch.setattr(submission, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(http_runtime.http_client, "apost", post)

    with pytest.raises(httpx.ReadTimeout):
        await submit_wjx(submit_proxy_lease_factory=acquire_proxy)
    assert checkouts == 1 and proxies == [_PROXY] * attempts and lease.expire_ts == expiry


@pytest.mark.asyncio
async def test_successful_retry_ends_submission(monkeypatch, submit_wjx) -> None:
    sent_urls = []

    async def post(url, **_kwargs):
        sent_urls.append(url)
        if len(sent_urls) == 1:
            raise httpx.ReadTimeout("response interrupted")
        return httpx.Response(200, text="success", request=httpx.Request("POST", url))

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    assert await submit_wjx()
    assert sent_urls == [_HTTPS] * 2


@pytest.mark.asyncio
async def test_bad_certificate_does_not_fall_back(monkeypatch, submit_wjx) -> None:
    cert_error = ssl.SSLCertVerificationError("certificate verification failed")
    calls = []

    async def post(url, **kwargs):
        calls.append((url, kwargs))
        if url == _HTTPS:
            raise httpx.ConnectError("TLS failed") from cert_error
        return httpx.Response(200, text="success", request=httpx.Request("POST", url))

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    with pytest.raises(http_runtime.SubmissionConnectionError) as error:
        await submit_wjx()
    assert isinstance(error.value.__cause__, httpx.ConnectError)
    assert [u for u, _ in calls] == [_HTTPS]


@pytest.mark.asyncio
async def test_stop_during_https_connection_prevents_http_post(monkeypatch, submit_wjx) -> None:
    signal, sent_urls = Event(), []

    async def post(url, **_kwargs):
        sent_urls.append(url)
        signal.set()
        raise httpx.ProxyError("631 Internal Server Error")

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    assert not await submit_wjx(stop_signal=signal)
    assert signal.is_set() and sent_urls == [_HTTPS]


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
async def test_submit_redirect_stops_without_following_it(
    monkeypatch, submit_wjx, fallback
) -> None:
    sent_urls = []

    async def post(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        sent_urls.append(url)
        if fallback and url == _HTTPS:
            raise httpx.ProxyError("631 Internal Server Error")
        return httpx.Response(307, headers={"Location": _HTTPS}, request=httpx.Request("POST", url))

    monkeypatch.setattr(http_runtime.http_client, "apost", post)
    with pytest.raises(SurveyProviderUnavailableAtRuntimeError):
        await submit_wjx()
    assert sent_urls == ([_HTTPS, _HTTP] if fallback else [_HTTPS])
