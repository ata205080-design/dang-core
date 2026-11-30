import pytest

from dang.integrations.ocrmypdf import OCRmyPDFProcessor
from dang.knowledge.ocr import (
    OCRDocumentTextExtractor,
    TesseractImageOCRProvider,
    TesseractPdfOCRProvider,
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
    assert isinstance(extractor._image_ocr_provider, TesseractImageOCRProvider)
    assert extractor._image_ocr_provider._max_pixels == 20_000_000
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
    assert isinstance(extractor._image_ocr_provider, TesseractImageOCRProvider)
    assert extractor._image_ocr_provider._max_pixels == 20_000_000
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
