from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import time
from typing import Protocol

from PIL import Image, ImageOps
from pypdf import PdfReader

from dang.knowledge.extractors import DocumentTextExtractor, ImageTextOCRProvider


class PDFOCRProcessor(Protocol):
    async def process(self, content: bytes) -> bytes: ...


class OCRProviderUnavailableError(RuntimeError):
    """The local OCR engine could not complete a recognition request."""


class PdfOCRProvider(Protocol):
    def extract_pdf_page(
        self,
        content: bytes,
        page_index: int,
        *,
        languages: str,
        timeout_seconds: float | None = None,
    ) -> str: ...


class TesseractImageOCRProvider:
    """Offline, bounded raster-image OCR using Pillow and the Tesseract CLI."""

    def __init__(
        self,
        *,
        binary: str = "tesseract",
        timeout_seconds: float = 30.0,
        max_pixels: int = 20_000_000,
        max_output_bytes: int = 2_000_000,
    ) -> None:
        if not binary.strip():
            raise ValueError("Tesseract binary path is required")
        if not 1 <= timeout_seconds <= 180:
            raise ValueError("OCR timeout must be between 1 and 180 seconds")
        if max_pixels < 1_000_000:
            raise ValueError("OCR pixel limit is too small")
        if max_output_bytes < 1024:
            raise ValueError("OCR output limit is too small")
        self._binary = binary
        self._timeout = timeout_seconds
        self._max_pixels = max_pixels
        self._max_output_bytes = max_output_bytes

    def extract_image(self, content: bytes, *, suffix: str, languages: str) -> str:
        expected_format = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}.get(suffix)
        if expected_format is None:
            raise ValueError("Unsupported image filename extension")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+]{1,63}", languages):
            raise ValueError("OCR language configuration is invalid")
        executable = shutil.which(self._binary)
        if executable is None:
            raise OCRProviderUnavailableError("Tesseract OCR binary is unavailable")
        try:
            with Image.open(io.BytesIO(content)) as source:
                if source.format != expected_format:
                    raise ValueError("Image content does not match its filename extension")
                if getattr(source, "is_animated", False):
                    raise ValueError("Animated images are not supported")
                if (
                    source.width < 1
                    or source.height < 1
                    or source.width * source.height > self._max_pixels
                ):
                    raise ValueError("Image dimensions exceed the configured OCR pixel limit")
                source.load()
                normalized = ImageOps.exif_transpose(source).convert("RGB")
                if normalized.width * normalized.height > self._max_pixels:
                    raise ValueError("Image dimensions exceed the configured OCR pixel limit")
                image_buffer = io.BytesIO()
                normalized.save(image_buffer, format="PNG", optimize=False)
                image_bytes = image_buffer.getvalue()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Image is malformed or exceeds safe decoding limits") from exc
        try:
            with tempfile.TemporaryFile() as output_file:
                result = subprocess.run(
                    [executable, "stdin", "stdout", "-l", languages, "--psm", "3"],
                    input=image_bytes,
                    stdout=output_file,
                    stderr=subprocess.DEVNULL,
                    timeout=self._timeout,
                    check=False,
                )
                if result.returncode != 0:
                    raise OCRProviderUnavailableError("Tesseract OCR returned an error")
                output_file.seek(0)
                output = output_file.read(self._max_output_bytes + 1)
        except subprocess.TimeoutExpired as exc:
            raise OCRProviderUnavailableError("Tesseract OCR timed out") from exc
        except OSError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR could not be started") from exc
        if len(output) > self._max_output_bytes:
            raise ValueError("OCR output exceeds the configured image limit")
        try:
            return output.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR returned invalid UTF-8") from exc


class TesseractPdfOCRProvider:
    """Offline PDF page OCR using PyMuPDF rendering and the Tesseract CLI."""

    def __init__(
        self,
        *,
        binary: str = "tesseract",
        timeout_seconds: float = 30.0,
        dpi: int = 200,
        max_pixels: int = 20_000_000,
        max_output_bytes: int = 2_000_000,
    ) -> None:
        if not binary.strip():
            raise ValueError("Tesseract binary path is required")
        if not 1 <= timeout_seconds <= 180:
            raise ValueError("OCR timeout must be between 1 and 180 seconds")
        if not 100 <= dpi <= 300:
            raise ValueError("OCR rendering DPI must be between 100 and 300")
        if max_pixels < 1_000_000:
            raise ValueError("OCR pixel limit is too small")
        if max_output_bytes < 1024:
            raise ValueError("OCR output limit is too small")
        self._binary = binary
        self._timeout = timeout_seconds
        self._dpi = dpi
        self._max_pixels = max_pixels
        self._max_output_bytes = max_output_bytes

    def extract_pdf_page(
        self,
        content: bytes,
        page_index: int,
        *,
        languages: str,
        timeout_seconds: float | None = None,
    ) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+]{1,63}", languages):
            raise ValueError("OCR language configuration is invalid")
        call_timeout = self._timeout
        if timeout_seconds is not None:
            if timeout_seconds <= 0:
                raise ValueError("OCR call timeout must be positive")
            call_timeout = min(call_timeout, timeout_seconds)
        executable = shutil.which(self._binary)
        if executable is None:
            raise OCRProviderUnavailableError("Tesseract OCR binary is unavailable")

        try:
            import fitz

            with fitz.open(stream=content, filetype="pdf") as document:
                if document.is_encrypted:
                    raise ValueError("Encrypted PDF documents cannot be OCR processed")
                if not 0 <= page_index < len(document):
                    raise ValueError("OCR page index is outside the PDF")
                page = document.load_page(page_index)
                scale = self._dpi / 72
                pixmap = page.get_pixmap(
                    matrix=fitz.Matrix(scale, scale),
                    alpha=False,
                )
                if pixmap.width * pixmap.height > self._max_pixels:
                    raise ValueError("Rendered PDF page exceeds the OCR pixel limit")
                image_bytes = pixmap.tobytes("png")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF page could not be rendered for OCR") from exc

        try:
            with tempfile.TemporaryFile() as output_file:
                result = subprocess.run(
                    [
                        executable,
                        "stdin",
                        "stdout",
                        "-l",
                        languages,
                        "--psm",
                        "3",
                    ],
                    input=image_bytes,
                    stdout=output_file,
                    stderr=subprocess.DEVNULL,
                    timeout=call_timeout,
                    check=False,
                )
                if result.returncode != 0:
                    raise OCRProviderUnavailableError("Tesseract OCR returned an error")
                output_file.seek(0)
                output = output_file.read(self._max_output_bytes + 1)
        except subprocess.TimeoutExpired as exc:
            raise OCRProviderUnavailableError("Tesseract OCR timed out") from exc
        except OSError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR could not be started") from exc

        if len(output) > self._max_output_bytes:
            raise ValueError("OCR output exceeds the configured page limit")
        try:
            return output.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR returned invalid UTF-8") from exc


class OCRDocumentTextExtractor(DocumentTextExtractor):
    """Extract document text and OCR supported raster images and scanned PDF pages."""

    def __init__(
        self,
        *,
        ocr_provider: PdfOCRProvider | None,
        image_ocr_provider: ImageTextOCRProvider | None = None,
        ocr_languages: str = "eng+fas+ara",
        max_ocr_pages: int = 50,
        max_ocr_seconds: float = 180.0,
        **limits: int,
    ) -> None:
        super().__init__(
            image_ocr_provider=image_ocr_provider,
            ocr_languages=ocr_languages,
            **limits,
        )
        if not ocr_languages.strip():
            raise ValueError("OCR language configuration is required")
        if not 1 <= max_ocr_pages <= 500:
            raise ValueError("Maximum OCR page count must be between 1 and 500")
        if not 1 <= max_ocr_seconds <= 600:
            raise ValueError("Maximum document OCR time must be between 1 and 600 seconds")
        self._ocr_provider = ocr_provider
        self._ocr_languages = ocr_languages
        self._max_ocr_pages = max_ocr_pages
        self._max_ocr_seconds = max_ocr_seconds

    def _extract_pdf(self, content: bytes) -> str:
        if not content.startswith(b"%PDF-"):
            raise ValueError("Unsupported or invalid PDF document")
        try:
            reader = PdfReader(io.BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDF documents are not supported")
            if len(reader.pages) > 500:
                raise ValueError("PDF exceeds the maximum page count")
            pages: list[str] = []
            output_chars = 0
            ocr_page_count = 0
            ocr_started_at = time.monotonic()
            for page_index, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                if not page_text.strip():
                    ocr_page_count += 1
                    if ocr_page_count > self._max_ocr_pages:
                        raise ValueError("PDF exceeds the configured OCR page limit")
                    if time.monotonic() - ocr_started_at >= self._max_ocr_seconds:
                        raise OCRProviderUnavailableError(
                            "PDF OCR exceeded the document time limit"
                        )
                    if self._ocr_provider is None:
                        raise ValueError(
                            "PDF page has no text layer and PDF OCR is not configured"
                        )
                    remaining_seconds = self._max_ocr_seconds - (
                        time.monotonic() - ocr_started_at
                    )
                    if remaining_seconds <= 0:
                        raise OCRProviderUnavailableError(
                            "PDF OCR exceeded the document time limit"
                        )
                    page_text = self._ocr_provider.extract_pdf_page(
                        content,
                        page_index,
                        languages=self._ocr_languages,
                        timeout_seconds=remaining_seconds,
                    )
                    if time.monotonic() - ocr_started_at > self._max_ocr_seconds:
                        raise OCRProviderUnavailableError(
                            "PDF OCR exceeded the document time limit"
                        )
                output_chars += len(page_text)
                if output_chars > self._max_output_chars:
                    raise ValueError("PDF text exceeds the configured output limit")
                pages.append(page_text)
            return "\n".join(pages)
        except (ValueError, OCRProviderUnavailableError):
            raise
        except Exception as exc:
            raise ValueError("PDF document is malformed or unreadable") from exc
