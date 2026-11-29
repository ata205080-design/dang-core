from __future__ import annotations

import asyncio
import struct
from collections.abc import Awaitable, Callable


class MalwareDetectedError(ValueError):
    """Raised when the malware scanner reports a malicious payload."""


class MalwareScannerUnavailableError(RuntimeError):
    """Raised when a malware scan cannot be completed safely."""


class ClamAVScanner:
    """Fail-closed ClamAV INSTREAM adapter with bounded chunks and timeouts."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 3310,
        timeout_seconds: float = 15.0,
        chunk_bytes: int = 64 * 1024,
        max_scan_bytes: int = 100 * 1024 * 1024,
        connection_factory: Callable[..., Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]] | None = None,
    ) -> None:
        if not host.strip():
            raise ValueError("ClamAV host is required")
        if not 1 <= port <= 65535:
            raise ValueError("ClamAV port is invalid")
        if timeout_seconds <= 0:
            raise ValueError("ClamAV timeout must be positive")
        if not 1 <= chunk_bytes <= 1024 * 1024:
            raise ValueError("ClamAV chunk size is invalid")
        if max_scan_bytes < 1:
            raise ValueError("ClamAV scan size limit must be positive")
        self._host = host.strip()
        self._port = port
        self._timeout = timeout_seconds
        self._chunk_bytes = chunk_bytes
        self._max_scan_bytes = max_scan_bytes
        self._connection_factory = connection_factory or asyncio.open_connection

    async def scan(self, content: bytes) -> None:
        if not content:
            raise ValueError("Cannot scan an empty document")
        if len(content) > self._max_scan_bytes:
            raise ValueError("Document exceeds malware scan size limit")

        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await asyncio.wait_for(
                self._connection_factory(self._host, self._port),
                timeout=self._timeout,
            )
            writer.write(b"zINSTREAM\0")
            for offset in range(0, len(content), self._chunk_bytes):
                chunk = content[offset : offset + self._chunk_bytes]
                writer.write(struct.pack("!I", len(chunk)))
                writer.write(chunk)
                # Apply transport backpressure per chunk instead of buffering the
                # entire uploaded object in the asyncio stream before draining.
                await asyncio.wait_for(writer.drain(), timeout=self._timeout)
            writer.write(struct.pack("!I", 0))
            await asyncio.wait_for(writer.drain(), timeout=self._timeout)
            response = await asyncio.wait_for(
                reader.readuntil(b"\0"),
                timeout=self._timeout,
            )
        except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
            raise MalwareScannerUnavailableError("ClamAV scan could not be completed") from exc
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass

        normalized = response[:-1].decode("ascii", errors="replace").strip()
        if normalized.endswith(" FOUND"):
            raise MalwareDetectedError("Malware detected in uploaded document")
        if not normalized.endswith(" OK"):
            raise MalwareScannerUnavailableError("ClamAV returned an invalid scan response")
