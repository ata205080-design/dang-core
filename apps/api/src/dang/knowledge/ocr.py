from __future__ import annotations

import io
import math
import re
import shutil
import subprocess
import time
from typing import Protocol

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader

from dang.knowledge.extractors import DocumentTextExtractor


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
    ) -> str: ...


class ImageOCRProvider(PdfOCRProvider, Protocol):
    def extract_image(
        self,
        content: bytes,
        *,
        languages: str,
        expected_format: str | None = None,
    ) -> str: ...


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

    def extract_image(
        self, content: bytes, *, languages: str, expected_format: str | None = None
    ) -> str:
        if not content:
            raise ValueError("Image content cannot be empty")
        if not re.fullmatch(r"[A-Za-z0-9_+-]{2,64}", languages):
            raise ValueError("OCR language configuration is invalid")
        executable = shutil.which(self._binary)
        if executable is None:
            raise OCRProviderUnavailableError("Tesseract OCR binary is unavailable")

        try:
            with Image.open(io.BytesIO(content)) as image:
                if image.format not in {"JPEG", "PNG"}:
                    raise ValueError("Only JPEG and PNG images are supported")
                if expected_format is not None and image.format != expected_format:
                    raise ValueError("Image bytes do not match the filename extension")
                width, height = image.size
                if width < 1 or height < 1 or width * height > self._max_pixels:
                    raise ValueError("Image exceeds the configured OCR pixel limit")
                image.verify()
            with Image.open(io.BytesIO(content)) as image:
                if image.format not in {"JPEG", "PNG"}:
                    raise ValueError("Only JPEG and PNG images are supported")
                if expected_format is not None and image.format != expected_format:
                    raise ValueError("Image bytes do not match the filename extension")
                if image.size[0] * image.size[1] > self._max_pixels:
                    raise ValueError("Image exceeds the configured OCR pixel limit")
                image.load()
                normalized = image.convert("RGB")
                output = io.BytesIO()
                normalized.save(output, format="PNG", optimize=False)
                image_bytes = output.getvalue()
        except ValueError:
            raise
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Image is malformed or unsafe for OCR") from exc

        try:
            result = subprocess.run(
                [executable, "stdin", "stdout", "-l", languages, "--psm", "3"],
                input=image_bytes,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OCRProviderUnavailableError("Tesseract OCR timed out") from exc
        except OSError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR could not be started") from exc
        if result.returncode != 0:
            raise OCRProviderUnavailableError("Tesseract OCR returned an error")
        if len(result.stdout) > self._max_output_bytes:
            raise ValueError("OCR output exceeds the configured image limit")
        try:
            return result.stdout.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR returned invalid UTF-8") from exc

    def extract_pdf_page(
        self,
        content: bytes,
        page_index: int,
        *,
        languages: str,
    ) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_+-]{2,64}", languages):
            raise ValueError("OCR language configuration is invalid")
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
                page_width = float(page.rect.width)
                page_height = float(page.rect.height)
                if (
                    not math.isfinite(page_width)
                    or not math.isfinite(page_height)
                    or page_width <= 0
                    or page_height <= 0
                ):
                    raise ValueError("PDF page dimensions are invalid for OCR")
                expected_width = math.ceil(page_width * scale)
                expected_height = math.ceil(page_height * scale)
                if expected_width * expected_height > self._max_pixels:
                    raise ValueError("PDF page exceeds the OCR pixel limit before rendering")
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
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OCRProviderUnavailableError("Tesseract OCR timed out") from exc
        except OSError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR could not be started") from exc

        if result.returncode != 0:
            raise OCRProviderUnavailableError("Tesseract OCR returned an error")
        if len(result.stdout) > self._max_output_bytes:
            raise ValueError("OCR output exceeds the configured page limit")
        try:
            return result.stdout.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise OCRProviderUnavailableError("Tesseract OCR returned invalid UTF-8") from exc


class OCRDocumentTextExtractor(DocumentTextExtractor):
    """Document extractor that OCRs PDF pages with no embedded text layer."""

    def __init__(
        self,
        *,
        ocr_provider: PdfOCRProvider,
        ocr_languages: str = "eng+fas+ara",
        max_ocr_pages: int = 50,
        max_ocr_seconds: float = 180.0,
        **limits: int,
    ) -> None:
        super().__init__(**limits)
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
                    page_text = self._ocr_provider.extract_pdf_page(
                        content,
                        page_index,
                        languages=self._ocr_languages,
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



class ImageOCRDocumentTextExtractor(OCRDocumentTextExtractor):
    """Document extractor that adds bounded JPEG and PNG OCR to the PDF pipeline."""

    def __init__(
        self,
        *,
        ocr_provider: ImageOCRProvider,
        ocr_languages: str = "eng+fas+ara",
        max_ocr_pages: int = 50,
        max_ocr_seconds: float = 180.0,
        **limits: int,
    ) -> None:
        super().__init__(
            ocr_provider=ocr_provider,
            ocr_languages=ocr_languages,
            max_ocr_pages=max_ocr_pages,
            max_ocr_seconds=max_ocr_seconds,
            **limits,
        )

    _IMAGE_MIMES = {
        ".jpg": {"image/jpeg"},
        ".jpeg": {"image/jpeg"},
        ".png": {"image/png"},
    }

    def extract(
        self,
        *,
        content: bytes,
        filename: str,
        content_type: str | None = None,
    ) -> str:
        suffix = self._suffix(filename)
        if suffix not in self._IMAGE_MIMES:
            return super().extract(
                content=content,
                filename=filename,
                content_type=content_type,
            )
        if not content:
            raise ValueError("Document content cannot be empty")
        if len(content) > self._max_bytes:
            raise ValueError("Document exceeds the configured size limit")
        normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
        if (
            normalized_type
            and normalized_type != "application/octet-stream"
            and normalized_type not in self._IMAGE_MIMES[suffix]
        ):
            raise ValueError("Unsupported or mismatched image content type")
        expected_format = "PNG" if suffix == ".png" else "JPEG"
        text = self._ocr_provider.extract_image(
            content,
            languages=self._ocr_languages,
            expected_format=expected_format,
        )
        normalized = self._normalize(text)
        if not normalized:
            raise ValueError("Image contains no extractable text")
        if len(normalized) > self._max_output_chars:
            raise ValueError("Extracted image text exceeds the configured output limit")
        return normalized
