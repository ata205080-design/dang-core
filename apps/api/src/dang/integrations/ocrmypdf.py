from __future__ import annotations

import asyncio
import io
import os
import re
import signal
import tempfile
from pathlib import Path

from pypdf import PdfReader


class PDFOCRProcessingError(RuntimeError):
    """Raised when OCRmyPDF cannot produce a safe searchable PDF."""


class OCRmyPDFProcessor:
    """Run OCRmyPDF without a shell in an isolated, resource-bounded process."""

    def __init__(
        self,
        *,
        executable: str = "ocrmypdf",
        languages: str = "eng+fas+ara",
        timeout_seconds: float = 180.0,
        max_input_bytes: int = 20 * 1024 * 1024,
        max_output_bytes: int = 100 * 1024 * 1024,
        max_pages: int = 500,
    ) -> None:
        if not executable.strip():
            raise ValueError("OCRmyPDF executable is required")
        if not re.fullmatch(r"[A-Za-z0-9_+.-]{2,128}", languages):
            raise ValueError("OCR language configuration is invalid")
        if not 1 <= timeout_seconds <= 600:
            raise ValueError("OCR timeout must be between 1 and 600 seconds")
        if not 1 <= max_input_bytes <= 100 * 1024 * 1024:
            raise ValueError("OCR input size limit is invalid")
        if not 1024 <= max_output_bytes <= 500 * 1024 * 1024:
            raise ValueError("OCR output size limit is invalid")
        if not 1 <= max_pages <= 500:
            raise ValueError("OCR page limit must be between 1 and 500")
        self._executable = executable
        self._languages = languages
        self._timeout = timeout_seconds
        self._max_input_bytes = max_input_bytes
        self._max_output_bytes = max_output_bytes
        self._max_pages = max_pages

    @staticmethod
    def _pdf_page_count(content: bytes) -> int:
        try:
            reader = PdfReader(io.BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDFs cannot be processed")
            page_count = len(reader.pages)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF input is malformed or unreadable") from exc
        if not 1 <= page_count <= 500:
            raise ValueError("PDF page count is outside the supported range")
        return page_count

    @staticmethod
    async def _kill_process_tree(process: asyncio.subprocess.Process) -> None:
        if os.name == "posix" and process.pid is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                process.kill()
        else:
            process.kill()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except TimeoutError:
            pass

    async def process(self, content: bytes) -> bytes:
        if not content.startswith(b"%PDF-"):
            raise ValueError("OCR input must be a PDF document")
        if len(content) > self._max_input_bytes:
            raise ValueError("PDF exceeds OCR input size limit")
        input_page_count = self._pdf_page_count(content)
        if input_page_count > self._max_pages:
            raise ValueError("PDF exceeds OCR page limit")

        with tempfile.TemporaryDirectory(prefix="dang-ocr-") as temporary_directory:
            source = Path(temporary_directory) / "source.pdf"
            destination = Path(temporary_directory) / "searchable.pdf"
            source.write_bytes(content)
            command = [
                self._executable,
                "--skip-text",
                "--deskew",
                "--rotate-pages",
                "--jobs",
                "1",
                "--language",
                self._languages,
                "--output-type",
                "pdf",
                "--quiet",
                str(source),
                str(destination),
            ]
            process: asyncio.subprocess.Process | None = None
            try:
                process_options = {
                    "stdout": asyncio.subprocess.DEVNULL,
                    "stderr": asyncio.subprocess.DEVNULL,
                }
                if os.name == "posix":
                    process_options["start_new_session"] = True
                process = await asyncio.create_subprocess_exec(
                    *command,
                    **process_options,
                )
                await asyncio.wait_for(
                    process.communicate(),
                    timeout=self._timeout,
                )
            except asyncio.CancelledError:
                # A cancelled worker coroutine must not leave OCRmyPDF (or its
                # Tesseract children) consuming CPU after the job lease is gone.
                if process is not None:
                    await self._kill_process_tree(process)
                raise
            except TimeoutError as exc:
                if process is not None:
                    await self._kill_process_tree(process)
                raise PDFOCRProcessingError("PDF OCR processing timed out") from exc
            except OSError as exc:
                if process is not None:
                    await self._kill_process_tree(process)
                raise PDFOCRProcessingError("PDF OCR engine is unavailable") from exc

            if process.returncode != 0:
                raise PDFOCRProcessingError("PDF OCR processing failed")
            if not destination.is_file():
                raise PDFOCRProcessingError("PDF OCR engine produced no output")
            output_size = destination.stat().st_size
            if output_size < 6 or output_size > self._max_output_bytes:
                raise PDFOCRProcessingError(
                    "OCR output is empty or exceeds the configured limit"
                )
            searchable_pdf = destination.read_bytes()
            if not searchable_pdf.startswith(b"%PDF-"):
                raise PDFOCRProcessingError("OCR engine produced an invalid PDF")

            try:
                output_reader = PdfReader(io.BytesIO(searchable_pdf), strict=True)
                if output_reader.is_encrypted:
                    raise PDFOCRProcessingError("OCR engine produced an encrypted PDF")
                if len(output_reader.pages) != input_page_count:
                    raise PDFOCRProcessingError(
                        "OCR output page count differs from the original PDF"
                    )
                extracted_chars = sum(
                    len(page.extract_text() or "")
                    for page in output_reader.pages
                )
            except PDFOCRProcessingError:
                raise
            except Exception as exc:
                raise PDFOCRProcessingError(
                    "OCR engine produced an unreadable PDF"
                ) from exc
            if extracted_chars == 0:
                raise PDFOCRProcessingError(
                    "OCR output contains no extractable text"
                )
            return searchable_pdf
