import socket
from unittest.mock import AsyncMock, Mock

import pytest

from software.app import question_media_adapter as media


@pytest.mark.parametrize("url", ["", "https://", "https://[", "https://example.test/image"])
async def test_invalid_or_unresolved_media_skips_download(monkeypatch, url):
    fetch = AsyncMock()
    monkeypatch.setattr(media.http_client, "aget", fetch)
    monkeypatch.setattr(media.socket, "getaddrinfo", Mock(side_effect=socket.gaierror()))
    assert await media.fetch_question_media(url) == b""
    fetch.assert_not_awaited()


@pytest.mark.parametrize(
    ("length", "chunks", "expected"),
    [
        ("invalid", [b"abc", b"d"], b"abcd"),
        ("1", [b"abc", b"de"], b""),
        (None, [b"abc", b"de"], b""),
        ("4", [b"abc", OSError("stream interrupted")], b""),
    ],
)
async def test_media_limits_actual_bytes_and_discards_partial_data(
    monkeypatch, length, chunks, expected
):
    async def stream(_chunk_size):
        for chunk in chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    response = Mock(headers={"content-length": length}, aiter_content=stream, aclose=AsyncMock())
    fetch = AsyncMock(return_value=response)
    addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))]
    monkeypatch.setattr(media.socket, "getaddrinfo", Mock(return_value=addresses))
    monkeypatch.setattr(media.http_client, "aget", fetch)
    monkeypatch.setattr(media, "_MAX_MEDIA_BYTES", 4)
    assert await media.fetch_question_media("https://example.test/image") == expected
    response.aclose.assert_awaited_once()
