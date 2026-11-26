import asyncio
from pathlib import Path

import pytest

from dang.integrations.ocrmypdf import OCRmyPDFProcessor, PDFOCRProcessingError


class FakeProcess:
    def __init__(self, returncode=0):
        self.returncode = returncode
        self.killed = False

    async def communicate(self):
        return b"", b""

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


@pytest.mark.asyncio
async def test_ocrmypdf_uses_safe_skip_text_command_and_returns_searchable_pdf(monkeypatch):
    calls = []

    async def fake_create(*args, **kwargs):
        calls.append((args, kwargs))
        Path(args[-1]).write_bytes(b"%PDF-1.7 searchable")
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    processor = OCRmyPDFProcessor(languages="eng+fas+ara")
    result = await processor.process(b"%PDF-1.7 original")
    command = calls[0][0]
    assert result == b"%PDF-1.7 searchable"
    assert "--skip-text" in command
    assert "--deskew" in command
    assert "--rotate-pages" in command
    assert "--jobs" in command
    assert "--language" in command
    assert "eng+fas+ara" in command
    assert "--output-type" in command
    assert calls[0][1]["stdout"] == asyncio.subprocess.DEVNULL


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_non_pdf_and_oversized_input():
    processor = OCRmyPDFProcessor(max_input_bytes=8)
    with pytest.raises(ValueError, match="must be a PDF"):
        await processor.process(b"not pdf")
    with pytest.raises(ValueError, match="input size"):
        await processor.process(b"%PDF-12345")


@pytest.mark.asyncio
async def test_ocrmypdf_fails_when_engine_returns_nonzero(monkeypatch):
    async def fake_create(*args, **kwargs):
        return FakeProcess(returncode=2)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(PDFOCRProcessingError, match="processing failed"):
        await OCRmyPDFProcessor().process(b"%PDF-1.7 original")


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_missing_or_invalid_output(monkeypatch):
    async def fake_create(*args, **kwargs):
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(PDFOCRProcessingError, match="no output"):
        await OCRmyPDFProcessor().process(b"%PDF-1.7 original")


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_unsafe_language_configuration():
    with pytest.raises(ValueError, match="language"):
        OCRmyPDFProcessor(languages="eng; touch /tmp/owned")
