import io
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image
from pypdf import PdfWriter

from dang.knowledge.ocr import (
    OCRDocumentTextExtractor,
    OCRProviderUnavailableError,
    TesseractImageOCRProvider,
    TesseractPdfOCRProvider,
)


def make_scanned_pdf(page_count=1):
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class OCRFake:
    def __init__(self, output="Recognized policy text"):
        self.output = output
        self.calls = []

    def extract_pdf_page(
        self, content, page_index, *, languages, timeout_seconds=None
    ):
        self.calls.append((content, page_index, languages, timeout_seconds))
        return f"{self.output} {page_index}"


def test_ocr_extractor_recognizes_scanned_pdf_pages_and_preserves_page_order():
    content = make_scanned_pdf(page_count=2)
    ocr = OCRFake()
    extractor = OCRDocumentTextExtractor(
        ocr_provider=ocr,
        ocr_languages="eng+fas+ara",
        max_ocr_pages=2,
    )
    text = extractor.extract(
        content=content,
        filename="scanned-policy.pdf",
        content_type="application/pdf",
    )
    assert text == "Recognized policy text 0\nRecognized policy text 1"
    assert [call[1] for call in ocr.calls] == [0, 1]
    assert all(call[2] == "eng+fas+ara" for call in ocr.calls)
    assert all(call[3] is not None and call[3] <= 180 for call in ocr.calls)


def test_ocr_extractor_enforces_scanned_page_limit():
    content = make_scanned_pdf(page_count=2)
    extractor = OCRDocumentTextExtractor(
        ocr_provider=OCRFake(),
        max_ocr_pages=1,
    )
    with pytest.raises(ValueError, match="OCR page limit"):
        extractor.extract(
            content=content,
            filename="scanned-policy.pdf",
            content_type="application/pdf",
        )


def test_ocr_extractor_enforces_total_document_timeout(monkeypatch):
    extractor = OCRDocumentTextExtractor(
        ocr_provider=OCRFake(),
        max_ocr_seconds=1,
    )
    clock = iter([0.0, 0.0, 0.0, 2.0])
    monkeypatch.setattr("dang.knowledge.ocr.time.monotonic", lambda: next(clock))
    with pytest.raises(OCRProviderUnavailableError, match="document time limit"):
        extractor.extract(
            content=make_scanned_pdf(),
            filename="scanned-policy.pdf",
            content_type="application/pdf",
        )


def test_ocr_extractor_fails_closed_when_local_ocr_engine_is_unavailable():
    class UnavailableOCR:
        def extract_pdf_page(
            self, content, page_index, *, languages, timeout_seconds=None
        ):
            raise OCRProviderUnavailableError("Tesseract unavailable")

    extractor = OCRDocumentTextExtractor(ocr_provider=UnavailableOCR())
    with pytest.raises(OCRProviderUnavailableError, match="unavailable"):
        extractor.extract(
            content=make_scanned_pdf(),
            filename="scanned-policy.pdf",
            content_type="application/pdf",
        )


def test_tesseract_provider_renders_page_and_invokes_cli_without_a_shell(monkeypatch):
    content = make_scanned_pdf()
    observed = {}

    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")

    def fake_run(args, **kwargs):
        observed["args"] = args
        observed["kwargs"] = kwargs
        kwargs["stdout"].write(b"Recognized text")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr("dang.knowledge.ocr.subprocess.run", fake_run)
    provider = TesseractPdfOCRProvider(timeout_seconds=20, dpi=150)
    text = provider.extract_pdf_page(
        content, 0, languages="eng+fas", timeout_seconds=5
    )

    assert text == "Recognized text"
    assert observed["args"] == [
        "/usr/bin/tesseract",
        "stdin",
        "stdout",
        "-l",
        "eng+fas",
        "--psm",
        "3",
    ]
    assert observed["kwargs"]["timeout"] == 5
    assert observed["kwargs"]["check"] is False
    assert observed["kwargs"]["input"].startswith(b"\x89PNG")
    assert observed["kwargs"]["stderr"] is subprocess.DEVNULL
    assert observed["kwargs"]["stdout"] is not subprocess.PIPE
    assert "shell" not in observed["kwargs"]


def test_tesseract_image_provider_uses_bounded_file_backed_output(monkeypatch):
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), "white").save(buffer, format="PNG")
    observed = {}
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")

    def fake_run(args, **kwargs):
        observed["args"] = args
        observed["kwargs"] = kwargs
        kwargs["stdout"].write(b"Image OCR text")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr("dang.knowledge.ocr.subprocess.run", fake_run)
    provider = TesseractImageOCRProvider(max_output_bytes=1024)
    result = provider.extract_image(
        buffer.getvalue(), suffix=".png", languages="eng+fas"
    )

    assert result == "Image OCR text"
    assert observed["kwargs"]["stderr"] is subprocess.DEVNULL
    assert observed["kwargs"]["stdout"] is not subprocess.PIPE
    assert observed["kwargs"]["timeout"] == 30


def test_tesseract_provider_bounds_output_before_reading_all_bytes(monkeypatch):
    content = make_scanned_pdf()
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")

    def fake_run(args, **kwargs):
        kwargs["stdout"].write(b"X" * 2048)
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr("dang.knowledge.ocr.subprocess.run", fake_run)
    provider = TesseractPdfOCRProvider(max_output_bytes=1024)
    with pytest.raises(ValueError, match="output exceeds"):
        provider.extract_pdf_page(content, 0, languages="eng")


def test_tesseract_provider_rejects_invalid_language_configuration():
    provider = TesseractPdfOCRProvider()
    with pytest.raises(ValueError, match="language"):
        provider.extract_pdf_page(
            make_scanned_pdf(),
            0,
            languages="eng; rm -rf /",
        )
    with pytest.raises(ValueError, match="language"):
        provider.extract_pdf_page(
            make_scanned_pdf(),
            0,
            languages="--help",
        )


def test_tesseract_provider_reports_missing_binary_without_running_process(monkeypatch):
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: None)
    monkeypatch.setattr(
        "dang.knowledge.ocr.subprocess.run",
        lambda *args, **kwargs: pytest.fail("Tesseract must not run when missing"),
    )
    provider = TesseractPdfOCRProvider()
    with pytest.raises(OCRProviderUnavailableError, match="binary"):
        provider.extract_pdf_page(make_scanned_pdf(), 0, languages="eng")
