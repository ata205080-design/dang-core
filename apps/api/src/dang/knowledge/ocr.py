from __future__ import annotations

from typing import Protocol


class PDFOCRProcessor(Protocol):
    async def process(self, content: bytes) -> bytes: ...
