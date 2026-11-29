import io
import sys
from types import SimpleNamespace

import pytest
from PIL import Image
from pypdf import PdfWriter

from dang.knowledge.ocr import (
    ImageOCRDocumentTextExtractor,
    OCRDocumentTextExtractor,
    OCRProviderUnavailableError,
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

    def extract_pdf_page(self, content, page_index, *, languages):
        self.calls.append((content, page_index, languages))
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
    clock = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr("dang.knowledge.ocr.time.monotonic", lambda: next(clock))
    with pytest.raises(OCRProviderUnavailableError, match="document time limit"):
        extractor.extract(
            content=make_scanned_pdf(),
            filename="scanned-policy.pdf",
            content_type="application/pdf",
        )


def test_ocr_extractor_fails_closed_when_local_ocr_engine_is_unavailable():
    class UnavailableOCR:
        def extract_pdf_page(self, content, page_index, *, languages):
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
        return SimpleNamespace(returncode=0, stdout=b"Recognized text", stderr=b"")

    monkeypatch.setattr("dang.knowledge.ocr.subprocess.run", fake_run)
    provider = TesseractPdfOCRProvider(timeout_seconds=20, dpi=150)
    text = provider.extract_pdf_page(content, 0, languages="eng+fas")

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
    assert observed["kwargs"]["timeout"] == 20
    assert observed["kwargs"]["check"] is False
    assert observed["kwargs"]["input"].startswith(b"\x89PNG")
    assert "shell" not in observed["kwargs"]


def test_tesseract_provider_rejects_invalid_language_configuration():
    provider = TesseractPdfOCRProvider()
    with pytest.raises(ValueError, match="language"):
        provider.extract_pdf_page(
            make_scanned_pdf(),
            0,
            languages="eng; rm -rf /",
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



def test_tesseract_provider_rejects_oversized_page_before_allocating_pixmap(monkeypatch):
    class OversizedPage:
        rect = SimpleNamespace(width=10_000, height=10_000)

        def get_pixmap(self, **kwargs):
            pytest.fail("Oversized PDF page must be rejected before rendering")

    class FakeDocument:
        is_encrypted = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def __len__(self):
            return 1

        def load_page(self, index):
            assert index == 0
            return OversizedPage()

    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")
    monkeypatch.setitem(
        sys.modules,
        "fitz",
        SimpleNamespace(
            open=lambda **kwargs: FakeDocument(),
            Matrix=lambda *args: object(),
        ),
    )
    provider = TesseractPdfOCRProvider(dpi=200, max_pixels=20_000_000)

    with pytest.raises(ValueError, match="before rendering"):
        provider.extract_pdf_page(b"pdf bytes", 0, languages="eng")



def make_image_bytes(image_format="PNG", size=(32, 24)):
    image = Image.new("RGB", size, "white")
    output = io.BytesIO()
    image.save(output, format=image_format)
    return output.getvalue()


@pytest.mark.parametrize(
    ("filename", "content_type", "image_format"),
    [
        ("sign.png", "image/png", "PNG"),
        ("scan.jpg", "image/jpeg", "JPEG"),
        ("scan.jpeg", "image/jpeg", "JPEG"),
    ],
)
def test_image_ocr_extracts_jpeg_and_png_with_tesseract(
    monkeypatch, filename, content_type, image_format
):
    observed = {}
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")

    def fake_run(args, **kwargs):
        observed["args"] = args
        observed["input"] = kwargs["input"]
        observed["timeout"] = kwargs["timeout"]
        return SimpleNamespace(returncode=0, stdout="متن تصویر".encode(), stderr=b"")

    monkeypatch.setattr("dang.knowledge.ocr.subprocess.run", fake_run)
    provider = TesseractPdfOCRProvider(timeout_seconds=20, max_pixels=1_000_000)
    extractor = ImageOCRDocumentTextExtractor(
        ocr_provider=provider,
        ocr_languages="eng+fas+ara",
        max_ocr_pages=2,
    )

    result = extractor.extract(
        content=make_image_bytes(image_format),
        filename=filename,
        content_type=content_type,
    )

    assert result == "متن تصویر"
    assert observed["args"][0] == "/usr/bin/tesseract"
    assert observed["args"][4] == "eng+fas+ara"
    assert observed["timeout"] == 20
    with Image.open(io.BytesIO(observed["input"])) as normalized:
        assert normalized.format == "PNG"
        assert normalized.mode == "RGB"


def test_image_ocr_rejects_mime_suffix_mismatch_before_scanning(monkeypatch):
    provider = TesseractPdfOCRProvider()
    extractor = ImageOCRDocumentTextExtractor(ocr_provider=provider)

    with pytest.raises(ValueError, match="mismatched"):
        extractor.extract(
            content=make_image_bytes(),
            filename="scan.png",
            content_type="image/jpeg",
        )


def test_image_ocr_rejects_oversized_dimensions_before_image_load(monkeypatch):
    class OversizedImage:
        format = "PNG"
        size = (10_000, 10_000)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def load(self):
            pytest.fail("Oversized image must be rejected before pixel allocation")

    monkeypatch.setattr("dang.knowledge.ocr.Image.open", lambda _: OversizedImage())
    provider = TesseractPdfOCRProvider(max_pixels=1_000_000)

    with pytest.raises(ValueError, match="pixel limit"):
        provider.extract_image(b"image bytes", languages="eng")


def test_image_ocr_fails_closed_when_tesseract_is_unavailable(monkeypatch):
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: None)
    provider = TesseractPdfOCRProvider()

    with pytest.raises(OCRProviderUnavailableError, match="unavailable"):
        provider.extract_image(make_image_bytes(), languages="eng")



def test_image_ocr_rejects_real_format_that_disagrees_with_extension(monkeypatch):
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")
    monkeypatch.setattr(
        "dang.knowledge.ocr.subprocess.run",
        lambda *args, **kwargs: pytest.fail("Mismatched image must not reach Tesseract"),
    )
    provider = TesseractPdfOCRProvider()

    with pytest.raises(ValueError, match="filename extension"):
        provider.extract_image(
            make_image_bytes("JPEG"),
            languages="eng",
            expected_format="PNG",
        )
