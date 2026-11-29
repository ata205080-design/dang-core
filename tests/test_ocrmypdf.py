import asyncio
import os
import signal
from pathlib import Path

import fitz
import pytest

from dang.integrations.ocrmypdf import OCRmyPDFProcessor, PDFOCRProcessingError


def make_pdf(text="Original searchable text"):
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    content = document.tobytes()
    document.close()
    return content


class FakeProcess:
    def __init__(self, returncode=0, *, pid=None, communicate_error=None):
        self.returncode = returncode
        self.pid = pid
        self.killed = False
        self.communicate_error = communicate_error

    async def communicate(self):
        if self.communicate_error:
            raise self.communicate_error
        return None, None

    def kill(self):
        self.killed = True

    async def wait(self):
        return self.returncode


@pytest.mark.asyncio
async def test_ocrmypdf_uses_safe_command_and_validates_searchable_output(monkeypatch):
    calls = []

    async def fake_create(*args, **kwargs):
        calls.append((args, kwargs))
        Path(args[-1]).write_bytes(make_pdf("Searchable OCR text"))
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    processor = OCRmyPDFProcessor(languages="eng+fas+ara")
    result = await processor.process(make_pdf())
    command = calls[0][0]
    assert result.startswith(b"%PDF-")
    assert "--skip-text" in command
    assert "--deskew" in command
    assert "--rotate-pages" in command
    assert "--jobs" in command
    assert "--language" in command
    assert "eng+fas+ara" in command
    assert "--output-type" in command
    assert calls[0][1]["stdout"] == asyncio.subprocess.DEVNULL
    assert calls[0][1]["stderr"] == asyncio.subprocess.DEVNULL


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_non_pdf_oversized_and_malformed_input():
    processor = OCRmyPDFProcessor(max_input_bytes=64)
    with pytest.raises(ValueError, match="must be a PDF"):
        await processor.process(b"not pdf")
    with pytest.raises(ValueError, match="input size"):
        await processor.process(b"%PDF-" + b"x" * 100)
    with pytest.raises(ValueError, match="malformed"):
        await processor.process(b"%PDF-1.7 invalid")


@pytest.mark.asyncio
async def test_ocrmypdf_fails_when_engine_returns_nonzero(monkeypatch):
    async def fake_create(*args, **kwargs):
        return FakeProcess(returncode=2)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(PDFOCRProcessingError, match="processing failed"):
        await OCRmyPDFProcessor().process(make_pdf())


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_missing_or_invalid_output(monkeypatch):
    async def fake_create(*args, **kwargs):
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(PDFOCRProcessingError, match="no output"):
        await OCRmyPDFProcessor().process(make_pdf())


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_output_with_changed_page_count(monkeypatch):
    async def fake_create(*args, **kwargs):
        Path(args[-1]).write_bytes(make_pdf("Different one-page output"))
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    two_page = fitz.open()
    two_page.new_page()
    two_page.new_page()
    content = two_page.tobytes()
    two_page.close()
    with pytest.raises(PDFOCRProcessingError, match="page count"):
        await OCRmyPDFProcessor().process(content)


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_output_without_searchable_text(monkeypatch):
    async def fake_create(*args, **kwargs):
        blank = fitz.open()
        blank.new_page()
        output = blank.tobytes()
        blank.close()
        Path(args[-1]).write_bytes(output)
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(PDFOCRProcessingError, match="no extractable text"):
        await OCRmyPDFProcessor().process(make_pdf())


@pytest.mark.asyncio
async def test_ocrmypdf_kills_process_when_timeout_occurs(monkeypatch):
    process = FakeProcess(communicate_error=TimeoutError())

    async def fake_create(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(PDFOCRProcessingError, match="timed out"):
        await OCRmyPDFProcessor().process(make_pdf())
    assert process.killed


@pytest.mark.asyncio
async def test_ocrmypdf_rejects_unsafe_language_configuration():
    with pytest.raises(ValueError, match="language"):
        OCRmyPDFProcessor(languages="eng; touch /tmp/owned")


def test_ocrmypdf_rejects_unreasonable_resource_limits():
    with pytest.raises(ValueError, match="timeout"):
        OCRmyPDFProcessor(timeout_seconds=0)
    with pytest.raises(ValueError, match="page limit"):
        OCRmyPDFProcessor(max_pages=0)



@pytest.mark.asyncio
async def test_ocrmypdf_kills_process_when_ingestion_task_is_cancelled(monkeypatch):
    class HangingProcess(FakeProcess):
        async def communicate(self):
            await asyncio.Event().wait()

    process = HangingProcess()

    async def fake_create(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    task = asyncio.create_task(OCRmyPDFProcessor().process(make_pdf()))
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert process.killed is True



@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group termination")
async def test_ocrmypdf_cancellation_kills_process_group_and_reaps_child(monkeypatch):
    class HangingProcess(FakeProcess):
        async def communicate(self):
            await asyncio.Event().wait()

    process = HangingProcess(pid=43210)
    killed_groups = []
    waited = []

    async def fake_create(*args, **kwargs):
        assert kwargs["start_new_session"] is True
        return process

    async def fake_killpg(pid, sig):
        killed_groups.append((pid, sig))

    async def fake_wait():
        waited.append(True)
        return -9

    process.wait = fake_wait
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    monkeypatch.setattr("dang.integrations.ocrmypdf.os.killpg", fake_killpg)

    task = asyncio.create_task(OCRmyPDFProcessor().process(make_pdf()))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert killed_groups == [(43210, signal.SIGKILL)]
    assert waited == [True]
