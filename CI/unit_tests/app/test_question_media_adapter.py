from __future__ import annotations

import asyncio
import socket

from software.app import question_media_adapter


class _FakeResponse:
    def __init__(self, content_length: str, chunks=None, *, fail_read: bool = False) -> None:
        self.headers = {"content-length": content_length}
        self._chunks = chunks or []
        self._fail_read = fail_read
        self.closed = False

    def raise_for_status(self) -> None:
        return None

    async def aiter_content(self, chunk_size: int):
        if self._fail_read:
            raise AssertionError("oversized response must not be read")
        assert chunk_size == 65536
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def test_public_url_validation_rejects_non_http_and_private_hosts(monkeypatch) -> None:
    assert question_media_adapter._is_public_http_url("file:///image.png") is False
    assert question_media_adapter._is_public_http_url("http://127.0.0.1/image.png") is False
    monkeypatch.setattr(
        question_media_adapter.socket,
        "getaddrinfo",
        lambda *_a, **_kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0)),
        ],
    )
    assert question_media_adapter._is_public_http_url("https://example.com/image.png") is False


def test_fetch_question_media_streams_or_rejects_oversized_and_closes(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(question_media_adapter, "_is_public_http_url", lambda _url: True)

    ok_resp = _FakeResponse("4", [b"ab", b"cd"])

    async def fake_get(url: str, **kwargs: object):
        calls.append((url, kwargs))
        return ok_resp

    monkeypatch.setattr(question_media_adapter.http_client, "aget", fake_get)
    assert (
        asyncio.run(question_media_adapter.fetch_question_media("https://example.com/a.png"))
        == b"abcd"
    )
    assert calls == [
        (
            "https://example.com/a.png",
            {"timeout": 8, "proxies": {}, "allow_redirects": False, "stream": True},
        )
    ]
    assert ok_resp.closed is True

    big_resp = _FakeResponse(str(5 * 1024 * 1024 + 1), fail_read=True)

    async def fake_big_get(_url: str, **_kwargs: object):
        return big_resp

    monkeypatch.setattr(question_media_adapter.http_client, "aget", fake_big_get)
    assert (
        asyncio.run(question_media_adapter.fetch_question_media("https://example.com/a.png")) == b""
    )
    assert big_resp.closed is True
