from __future__ import annotations

import io
import re
import shutil
import subprocess
import time
from typing import Protocol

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


class TesseractImageOCRProvider:
    """Offline OCR for bounded JPEG/PNG images using PyMuPDF and Tesseract."""

    def __init__(
        self,
        *,
        languages: str,
        binary: str = "tesseract",
        timeout_seconds: float = 45.0,
        dpi: int = 200,
        max_pixels: int = 20_000_000,
        max_output_bytes: int = 4_000_000,
    ) -> None:
        if not binary.strip():
            raise ValueError("Tesseract binary path is required")
        if not re.fullmatch(r"[A-Za-z0-9_+-]{2,64}", languages):
            raise ValueError("OCR language configuration is invalid")
        if not 1 <= timeout_seconds <= 180:
            raise ValueError("OCR timeout must be between 1 and 180 seconds")
        if not 100 <= dpi <= 300 or max_pixels < 1_000_000 or max_output_bytes < 1024:
            raise ValueError("Image OCR limits are invalid")
        self._binary = binary
        self._languages = languages
        self._timeout = timeout_seconds
        self._dpi = dpi
        self._max_pixels = max_pixels
        self._max_output_bytes = max_output_bytes

    async def extract(self, content: bytes, *, filename: str) -> str:
        import asyncio

        return await asyncio.to_thread(self._extract_sync, content, filename=filename)

    def _extract_sync(self, content: bytes, *, filename: str) -> str:
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix not in {"jpg", "jpeg", "png"}:
            raise ValueError("Image OCR supports only JPG, JPEG and PNG")
        if not content or len(content) > 20 * 1024 * 1024:
            raise ValueError("Image is empty or exceeds the OCR input limit")
        if suffix in {"jpg", "jpeg"} and not content.startswith(b"\xff\xd8\xff"):
            raise ValueError("Image content does not match its JPEG extension")
        if suffix == "png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Image content does not match its PNG extension")
        executable = shutil.which(self._binary)
        if executable is None:
            raise OCRProviderUnavailableError("Tesseract OCR binary is unavailable")
        try:
            import fitz

            with fitz.open(stream=content) as document:
                if len(document) != 1:
                    raise ValueError("Image must contain exactly one frame")
                pixmap = document[0].get_pixmap(
                    matrix=fitz.Matrix(self._dpi / 72, self._dpi / 72),
                    alpha=False,
                )
                if pixmap.width * pixmap.height > self._max_pixels:
                    raise ValueError("Image exceeds the configured OCR pixel limit")
                image_bytes = pixmap.tobytes("png")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Image is malformed or cannot be decoded") from exc
        try:
            result = subprocess.run(
                [executable, "stdin", "stdout", "-l", self._languages, "--psm", "3"],
                input=image_bytes,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OCRProviderUnavailableError("Tesseract image OCR timed out") from exc
        except OSError as exc:
            raise OCRProviderUnavailableError("Tesseract image OCR could not be started") from exc
        if result.returncode != 0:
            raise OCRProviderUnavailableError("Tesseract image OCR returned an error")
        if len(result.stdout) > self._max_output_bytes:
            raise ValueError("Image OCR output exceeds the configured limit")
        try:
            text = result.stdout.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise OCRProviderUnavailableError("Tesseract returned invalid UTF-8") from exc
        if not text:
            raise ValueError("Image contains no recognizable text")
        return text


class TesseractImageOCRProvider:
    """Offline OCR for bounded JPEG/PNG images using PyMuPDF and Tesseract."""

    def __init__(
        self,
        *,
        binary: str = "tesseract",
        languages: str,
        timeout_seconds: float = 45.0,
        dpi: int = 200,
        max_pixels: int = 20_000_000,
        max_output_bytes: int = 4_000_000,
    ) -> None:
        if not binary.strip():
            raise ValueError("Tesseract binary path is required")
        if not re.fullmatch(r"[A-Za-z0-9_+-]{2,64}", languages):
            raise ValueError("OCR language configuration is invalid")
        if not 1 <= timeout_seconds <= 180:
            raise ValueError("OCR timeout must be between 1 and 180 seconds")
        if not 100 <= dpi <= 300 or max_pixels < 1_000_000 or max_output_bytes < 1024:
            raise ValueError("Image OCR limits are invalid")
        self._binary = binary
        self._languages = languages
        self._timeout = timeout_seconds
        self._dpi = dpi
        self._max_pixels = max_pixels
        self._max_output_bytes = max_output_bytes

    async def extract(self, content: bytes, *, filename: str) -> str:
        import asyncio

        return await asyncio.to_thread(self._extract_sync, content, filename=filename)

    def _extract_sync(self, content: bytes, *, filename: str) -> str:
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix not in {"jpg", "jpeg", "png"}:
            raise ValueError("Image OCR supports only JPG, JPEG and PNG")
        if not content or len(content) > 20 * 1024 * 1024:
            raise ValueError("Image is empty or exceeds the OCR input limit")
        if suffix in {"jpg", "jpeg"} and not content.startswith(b"\xff\xd8\xff"):
            raise ValueError("Image content does not match its JPEG extension")
        if suffix == "png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Image content does not match its PNG extension")
        executable = shutil.which(self._binary)
        if executable is None:
            raise OCRProviderUnavailableError("Tesseract OCR binary is unavailable")
        try:
            import fitz

            with fitz.open(stream=content) as document:
                if len(document) != 1:
                    raise ValueError("Image must contain exactly one frame")
                pixmap = document[0].get_pixmap(
                    matrix=fitz.Matrix(self._dpi / 72, self._dpi / 72),
                    alpha=False,
                )
                if pixmap.width * pixmap.height > self._max_pixels:
                    raise ValueError("Image exceeds the configured OCR pixel limit")
                image_bytes = pixmap.tobytes("png")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Image is malformed or cannot be decoded") from exc
        try:
            result = subprocess.run(
                [executable, "stdin", "stdout", "-l", self._languages, "--psm", "3"],
                input=image_bytes,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OCRProviderUnavailableError("Tesseract image OCR timed out") from exc
        except OSError as exc:
            raise OCRProviderUnavailableError("Tesseract image OCR could not be started") from exc
        if result.returncode != 0:
            raise OCRProviderUnavailableError("Tesseract image OCR returned an error")
        if len(result.stdout) > self._max_output_bytes:
            raise ValueError("Image OCR output exceeds the configured limit")
        try:
            text = result.stdout.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise OCRProviderUnavailableError("Tesseract returned invalid UTF-8") from exc
        if not text:
            raise ValueError("Image contains no recognizable text")
        return text
