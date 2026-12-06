import asyncio
import struct

import pytest

from dang.integrations.clamav import (
    ClamAVScanner,
    MalwareDetectedError,
    MalwareScannerUnavailableError,
)


async def _clamav_server(response: bytes, captured: list[bytes]):
    async def handle(reader, writer):
        try:
            command = await reader.readexactly(10)
            captured.append(command)
            payload = bytearray()
            while True:
                size = struct.unpack("!I", await reader.readexactly(4))[0]
                if size == 0:
                    break
                payload.extend(await reader.readexactly(size))
            captured.append(bytes(payload))
            writer.write(response + b"\0")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    return await asyncio.start_server(handle, "127.0.0.1", 0)


@pytest.mark.asyncio
async def test_clamav_scanner_sends_bounded_instream_chunks_and_accepts_clean_file():
    captured = []
    server = await _clamav_server(b"stream: OK", captured)
    port = server.sockets[0].getsockname()[1]
    try:
        scanner = ClamAVScanner(
            host="127.0.0.1",
            port=port,
            chunk_bytes=3,
            max_scan_bytes=10,
        )
        await scanner.scan(b"cleanfile")
    finally:
        server.close()
        await server.wait_closed()

    assert captured == [b"zINSTREAM\0", b"cleanfile"]


@pytest.mark.asyncio
async def test_clamav_scanner_rejects_detected_malware():
    captured = []
    server = await _clamav_server(b"stream: Eicar-Test-Signature FOUND", captured)
    port = server.sockets[0].getsockname()[1]
    try:
        scanner = ClamAVScanner(host="127.0.0.1", port=port)
        with pytest.raises(MalwareDetectedError, match="Malware detected"):
            await scanner.scan(b"infected")
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_clamav_scanner_fails_closed_on_unavailable_service():
    async def unavailable(host, port):
        raise OSError("connection refused")

    scanner = ClamAVScanner(
        host="127.0.0.1",
        connection_factory=unavailable,
    )
    with pytest.raises(MalwareScannerUnavailableError, match="could not be completed"):
        await scanner.scan(b"document")


@pytest.mark.asyncio
async def test_clamav_scanner_rejects_oversized_payload_before_network_call():
    called = False

    async def unexpected(host, port):
        nonlocal called
        called = True
        raise AssertionError("network must not be called")

    scanner = ClamAVScanner(
        host="127.0.0.1",
        connection_factory=unexpected,
        max_scan_bytes=3,
    )
    with pytest.raises(ValueError, match="scan size limit"):
        await scanner.scan(b"four")
    assert not called



@pytest.mark.asyncio
async def test_clamav_scanner_fails_closed_on_unrecognized_response():
    captured = []
    server = await _clamav_server(b"stream: MAYBE", captured)
    port = server.sockets[0].getsockname()[1]
    try:
        scanner = ClamAVScanner(host="127.0.0.1", port=port)
        with pytest.raises(MalwareScannerUnavailableError, match="invalid scan response"):
            await scanner.scan(b"document")
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_clamav_scanner_rejects_empty_payload_without_network_call():
    called = False

    async def unexpected(host, port):
        nonlocal called
        called = True
        raise AssertionError("network must not be called")

    scanner = ClamAVScanner(host="127.0.0.1", connection_factory=unexpected)
    with pytest.raises(ValueError, match="empty document"):
        await scanner.scan(b"")
    assert not called
