import asyncio
import io
import socket
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import account_pool_service
from app.services.custom import proxy_service


@pytest.mark.asyncio
async def test_proxy_probes_reject_nonpublic_dns_results(monkeypatch):
    port = 1080
    records = [
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("1.1.1.1", port)),
        (socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("::ffff:127.0.0.1", port, 0, 0)),
    ]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", AsyncMock(return_value=records))
    connect = AsyncMock()
    monkeypatch.setattr(asyncio, "open_connection", connect)

    assert await proxy_service.probe_proxy_tcp("proxy.invalid", port) is False
    assert await proxy_service.probe_socks5_handshake("proxy.invalid", port) is False
    connect.assert_not_awaited()


@pytest.mark.asyncio
async def test_proxy_probe_connects_to_the_checked_address(monkeypatch):
    port = 1080
    address = "1.1.1.1"
    records = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, port))]
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", AsyncMock(return_value=records))
    writer = SimpleNamespace(close=Mock(), wait_closed=AsyncMock())
    connect = AsyncMock(return_value=(None, writer))
    monkeypatch.setattr(asyncio, "open_connection", connect)

    assert await proxy_service.probe_proxy_tcp("proxy.invalid", port) is True
    connect.assert_awaited_once_with(address, port, flags=socket.AI_NUMERICHOST)
    writer.close.assert_called_once()


@pytest.mark.parametrize(
    ("file_limit", "archive_limit", "allowed"),
    [(8, 16, True), (7, 16, False), (8, 15, False)],
)
def test_session_archive_checks_expanded_sizes(monkeypatch, file_limit, archive_limit, allowed):
    monkeypatch.setattr(account_pool_service, "MAX_SESSION_UPLOAD_BYTES", file_limit)
    monkeypatch.setattr(account_pool_service, "MAX_SESSION_ARCHIVE_BYTES", archive_limit)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("one.session", b"a" * 8)
        archive.writestr("two.session", b"a" * 8)
        archive.writestr("ignored.txt", b"a" * 64)
    with zipfile.ZipFile(buffer) as archive:
        if allowed:
            entries = account_pool_service._archive_session_entries(archive)
            assert [entry.filename for entry in entries] == ["one.session", "two.session"]
        else:
            with pytest.raises(account_pool_service.SessionUploadTooLarge):
                account_pool_service._archive_session_entries(archive)


def test_session_archive_rejects_codec_without_bounded_decompression():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_LZMA) as archive:
        archive.writestr("one.session", b"data")
    with zipfile.ZipFile(buffer) as archive:
        with pytest.raises(account_pool_service.UnsupportedSessionArchive):
            account_pool_service._archive_session_entries(archive)


@pytest.mark.asyncio
async def test_session_upload_rejects_oversized_request_before_creating_pool(monkeypatch):
    monkeypatch.setattr(account_pool_service, "MAX_SESSION_UPLOAD_BYTES", 8)
    create_pool = AsyncMock()
    monkeypatch.setattr(account_pool_service, "get_or_create_pool", create_pool)
    upload = SimpleNamespace(filename="one.session", content_type="", read=AsyncMock(return_value=b"a" * 9))

    with pytest.raises(account_pool_service.SessionUploadTooLarge):
        await account_pool_service.bulk_upload_sessions(None, 1, upload)
    upload.read.assert_awaited_once_with(9)
    create_pool.assert_not_awaited()
