from __future__ import annotations

import asyncio

import pytest

import software.network.http.async_client as async_http_client
import software.network.http.client as http_client


class _FakeResponse:
    def __init__(
        self, *, status_code: int = 200, text: str = "ok", content: bytes = b"ok", chunks=None
    ) -> None:
        self.status_code, self.headers, self.text, self.content = (
            status_code,
            {"x-test": "1"},
            text,
            content,
        )
        self._chunks = list(chunks or [b"a", b"", b"b"])
        self.raise_called, self.closed = 0, False

    def json(self):
        return {"ok": True}

    def raise_for_status(self) -> None:
        self.raise_called += 1

    def iter_bytes(self, chunk_size: int):
        del chunk_size
        yield from self._chunks

    async def aiter_bytes(self, chunk_size: int):
        del chunk_size
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class _FakeStreamCtx:
    def __init__(self, response: _FakeResponse, enter_error: Exception | None = None) -> None:
        self.response, self.enter_error, self.enter_calls, self.exit_calls = (
            response,
            enter_error,
            0,
            0,
        )

    def __enter__(self):
        return self.response

    def __exit__(self, *_args) -> None:
        self.exit_calls += 1

    async def __aenter__(self):
        self.enter_calls += 1
        if self.enter_error is not None:
            raise self.enter_error
        return self.response

    async def __aexit__(self, *_args) -> None:
        self.exit_calls += 1


class _FakeAsyncClient:
    def __init__(
        self,
        *,
        request_response=None,
        stream_ctx=None,
        stream_error: Exception | None = None,
        **_kw,
    ) -> None:
        self.request_response = request_response or _FakeResponse()
        self.stream_ctx = stream_ctx or _FakeStreamCtx(_FakeResponse(), enter_error=stream_error)
        self.request_calls, self.stream_calls, self.close_calls = [], [], 0

    async def request(self, method: str, url: str, **kw):
        self.request_calls.append({"method": method, "url": url, **kw})
        return self.request_response

    def stream(self, method: str, url: str, **kw):
        self.stream_calls.append({"method": method, "url": url, **kw})
        return self.stream_ctx

    async def aclose(self) -> None:
        self.close_calls += 1


def test_resolve_proxy_and_normalize_timeout_cover_requests_shapes() -> None:
    assert http_client._resolve_proxy(None, "https://example.com") == (None, True)
    assert http_client._resolve_proxy({}, "https://example.com") == (None, False)
    assert http_client._resolve_proxy("http://1.1.1.1:80", "https://example.com") == (
        "http://1.1.1.1:80",
        False,
    )
    assert http_client._resolve_proxy(
        {"http": "http://a", "https": "http://b"}, "https://example.com"
    ) == ("http://b", False)
    assert http_client._resolve_proxy({"http": "http://a"}, "http://example.com") == (
        "http://a",
        False,
    )
    assert http_client._normalize_timeout(None) is None and http_client._normalize_timeout(3) == 3.0
    pair = http_client._normalize_timeout((1, 2))
    assert (pair.connect, pair.read) == (1.0, 2.0)
    assert http_client._normalize_timeout((1, 2, 3, 4)).pool == 4.0


def test_stream_response_iter_content_closes_once() -> None:
    ctx, released = _FakeStreamCtx(_FakeResponse()), []
    wrapper = http_client._StreamResponse(ctx.response, ctx, lambda: released.append("released"))
    assert list(wrapper.iter_content(chunk_size=16)) == [b"a", b"b"]
    wrapper.close()
    assert ctx.exit_calls == 1 and released == ["released"]


@pytest.mark.asyncio
async def test_async_stream_response_aiter_content_closes_once() -> None:
    ctx, released = _FakeStreamCtx(_FakeResponse()), []
    wrapper = async_http_client._AsyncStreamResponse(
        ctx.response, ctx, lambda: asyncio.sleep(0, result=released.append("released"))
    )
    assert [c async for c in wrapper.aiter_content(chunk_size=16)] == [b"a", b"b"]
    await wrapper.aclose()
    assert ctx.exit_calls == 1 and released == ["released"]


@pytest.mark.asyncio
async def test_async_request_stream_uses_cached_client_and_keeps_it_open_until_close(
    monkeypatch,
) -> None:
    ctx = _FakeStreamCtx(_FakeResponse())
    fake_client = _FakeAsyncClient(stream_ctx=ctx)
    monkeypatch.setattr(
        async_http_client, "_client_manager", async_http_client._AsyncClientManager()
    )
    monkeypatch.setattr(async_http_client.httpx, "AsyncClient", lambda **_kw: fake_client)
    wrapped = await async_http_client.request(
        "GET", "https://example.com", stream=True, timeout=(1, 2)
    )
    assert (
        isinstance(wrapped, async_http_client._AsyncStreamResponse)
        and fake_client.request_calls == []
    )
    assert len(fake_client.stream_calls) == 1 and fake_client.stream_calls[0]["method"] == "GET"
    t = fake_client.stream_calls[0]["timeout"]
    assert (t.connect, t.read, t.write, t.pool) == (1.0, 2.0, 2.0, 1.0)
    assert fake_client.close_calls == 0 and ctx.enter_calls == 1
    await wrapped.aclose()
    assert fake_client.close_calls == 0 and ctx.exit_calls == 1


@pytest.mark.asyncio
async def test_async_request_stream_releases_client_when_send_fails(monkeypatch) -> None:
    fake_client, manager = (
        _FakeAsyncClient(stream_error=RuntimeError("boom")),
        async_http_client._AsyncClientManager(),
    )
    monkeypatch.setattr(async_http_client, "_client_manager", manager)
    monkeypatch.setattr(async_http_client.httpx, "AsyncClient", lambda **_kw: fake_client)
    with pytest.raises(RuntimeError, match="boom"):
        await async_http_client.request("GET", "https://example.com", stream=True)
    assert (
        fake_client.close_calls == 0 and next(iter(manager._clients.values())).active_requests == 0
    )


@pytest.mark.asyncio
async def test_async_client_manager_reuses_client_and_scope_owns_per_run(monkeypatch) -> None:
    manager, created = async_http_client._AsyncClientManager(), []
    monkeypatch.setattr(
        manager, "_create_client", lambda **_kw: created.append(_FakeAsyncClient()) or created[-1]
    )
    assert isinstance(await manager.request("GET", "https://example.com"), _FakeResponse)
    assert isinstance(await manager.request("GET", "https://example.com"), _FakeResponse)
    assert len(created) == 1

    managers = []
    monkeypatch.setattr(
        async_http_client._AsyncClientManager,
        "_create_client",
        lambda m, **_kw: managers.append(m) or _FakeAsyncClient(),
    )
    async with async_http_client.async_client_scope():
        m1 = async_http_client._current_client_manager()
        await async_http_client.get("https://example.com")
    async with async_http_client.async_client_scope():
        m2 = async_http_client._current_client_manager()
        await async_http_client.get("https://example.com")
    assert m1 is not m2 and managers == [m1, m2] and not m1._clients and not m2._clients
