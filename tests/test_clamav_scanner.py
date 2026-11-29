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
async def test_clamav_scanner_drains_after_each_chunk_to_bound_transport_buffer():
    reader = asyncio.StreamReader()
    reader.feed_data(b"stream: OK\\0")
    reader.feed_eof()

    class BackpressureWriter:
        def __init__(self):
            self.pending = 0
            self.max_pending = 0
            self.drain_calls = 0
            self.closed = False

        def write(self, data):
            self.pending += len(data)
            self.max_pending = max(self.max_pending, self.pending)

        async def drain(self):
            self.drain_calls += 1
            self.pending = 0

        def close(self):
            self.closed = True

        async def wait_closed(self):
            return None

    writer = BackpressureWriter()

    async def connect(host, port):
        return reader, writer

    scanner = ClamAVScanner(
        host="clamav.internal",
        chunk_bytes=3,
        max_scan_bytes=32,
        connection_factory=connect,
    )
    await scanner.scan(b"1234567")

    assert writer.drain_calls == 4  # three data chunks plus the terminator
    assert writer.max_pending <= 17  # initial command plus one 4-byte prefix and one 3-byte chunk
    assert writer.closed is True
