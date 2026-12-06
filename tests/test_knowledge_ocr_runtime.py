import pytest

from dang.integrations.ocrmypdf import OCRmyPDFProcessor
from dang.knowledge.ocr import (
    OCRDocumentTextExtractor,
    TesseractPdfOCRProvider,
    validate_tesseract_languages,
)
from dang.knowledge.runtime_factory import build_pdf_ocr_components


def test_default_ocrmypdf_engine_returns_base_extractor_and_async_processor():
    extractor, processor = build_pdf_ocr_components(
        engine="ocrmypdf",
        languages="eng+fas+ara",
        timeout_seconds=120,
        max_input_bytes=1024 * 1024,
        max_output_bytes=2 * 1024 * 1024,
        max_pages=25,
        max_expanded_bytes=4 * 1024 * 1024,
    )
    assert type(extractor).__name__ == "DocumentTextExtractor"
    assert extractor._max_bytes == 2 * 1024 * 1024
    assert isinstance(processor, OCRmyPDFProcessor)


def test_tesseract_engine_returns_page_ocr_extractor_without_second_pdf_processor():
    extractor, processor = build_pdf_ocr_components(
        engine="tesseract",
        languages="eng+fas+ara",
        timeout_seconds=30,
        max_input_bytes=1024 * 1024,
        max_output_bytes=2 * 1024 * 1024,
        max_pages=25,
        max_expanded_bytes=4 * 1024 * 1024,
        tesseract_dpi=150,
    )
    assert isinstance(extractor, OCRDocumentTextExtractor)
    assert processor is None
    assert isinstance(extractor._ocr_provider, TesseractPdfOCRProvider)
    assert extractor._ocr_provider._max_output_bytes == 2_000_000
    assert extractor._max_ocr_seconds == 30


def test_unknown_ocr_engine_is_rejected():
    with pytest.raises(RuntimeError, match="DANG_OCR_ENGINE"):
        build_pdf_ocr_components(
            engine="unknown",
            languages="eng",
            timeout_seconds=30,
            max_input_bytes=1024 * 1024,
            max_output_bytes=2 * 1024 * 1024,
            max_pages=25,
            max_expanded_bytes=4 * 1024 * 1024,
        )



def test_tesseract_language_preflight_accepts_installed_language_packs(monkeypatch):
    import subprocess

    from dang.knowledge import ocr

    monkeypatch.setattr(ocr.shutil, "which", lambda binary: "/usr/bin/tesseract")
    monkeypatch.setattr(
        ocr.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout="List of available languages (2):\neng\nfas\n"
        ),
    )

    assert validate_tesseract_languages("tesseract", "eng+fas") == ("eng", "fas")


def test_tesseract_language_preflight_rejects_missing_language_pack(monkeypatch):
    import subprocess

    from dang.knowledge import ocr

    monkeypatch.setattr(ocr.shutil, "which", lambda binary: "/usr/bin/tesseract")
    monkeypatch.setattr(
        ocr.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout="List of available languages (1):\neng\n"
        ),
    )

    with pytest.raises(RuntimeError, match="not installed: fas"):
        validate_tesseract_languages("tesseract", "eng+fas")


def test_tesseract_language_preflight_fails_when_binary_is_missing(monkeypatch):
    from dang.knowledge import ocr

    monkeypatch.setattr(ocr.shutil, "which", lambda binary: None)
    with pytest.raises(RuntimeError, match="binary is unavailable"):
        validate_tesseract_languages("tesseract", "eng")


def test_tesseract_language_preflight_fails_on_invalid_language_code():
    with pytest.raises(RuntimeError, match="invalid Tesseract language codes"):
        validate_tesseract_languages("tesseract", "eng;fas")



def test_tesseract_language_preflight_fails_closed_on_timeout(monkeypatch):
    import subprocess

    from dang.knowledge import ocr

    monkeypatch.setattr(ocr.shutil, "which", lambda binary: "/usr/bin/tesseract")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], timeout=10)

    monkeypatch.setattr(ocr.subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="language-pack check failed"):
        validate_tesseract_languages("tesseract", "eng")
