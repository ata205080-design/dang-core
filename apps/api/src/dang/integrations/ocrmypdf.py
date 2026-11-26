from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path


class PDFOCRProcessingError(RuntimeError):
    """Raised when OCRmyPDF cannot produce a safe searchable PDF."""


class OCRmyPDFProcessor:
    """Run OCRmyPDF without a shell, using an isolated temporary directory."""

    def __init__(
        self,
        *,
        executable: str = "ocrmypdf",
        languages: str = "eng+fas+ara",
        timeout_seconds: float = 180.0,
        max_input_bytes: int = 20 * 1024 * 1024,
        max_output_bytes: int = 100 * 1024 * 1024,
    ) -> None:
        if not executable.strip():
            raise ValueError("OCRmyPDF executable is required")
        if not re.fullmatch(r"[A-Za-z0-9_+.-]{2,128}", languages):
            raise ValueError("OCR language configuration is invalid")
        if timeout_seconds <= 0 or max_input_bytes < 1 or max_output_bytes < 1:
            raise ValueError("OCR resource limits must be positive")
        self._executable = executable
        self._languages = languages
        self._timeout = timeout_seconds
        self._max_input_bytes = max_input_bytes
        self._max_output_bytes = max_output_bytes

    async def process(self, content: bytes) -> bytes:
        if not content.startswith(b"%PDF-"):
            raise ValueError("OCR input must be a PDF document")
        if len(content) > self._max_input_bytes:
            raise ValueError("PDF exceeds OCR input size limit")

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
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=self._timeout,
                )
            except TimeoutError as exc:
                if process is not None:
                    process.kill()
                    await process.wait()
                raise PDFOCRProcessingError("PDF OCR processing timed out") from exc
            except OSError as exc:
                raise PDFOCRProcessingError("PDF OCR engine is unavailable") from exc

            if process.returncode != 0:
                # Do not expose engine output: it may contain document-derived content.
                _ = stderr
                raise PDFOCRProcessingError("PDF OCR processing failed")
            if not destination.is_file():
                raise PDFOCRProcessingError("PDF OCR engine produced no output")
            output_size = destination.stat().st_size
            if output_size < 6 or output_size > self._max_output_bytes:
                raise PDFOCRProcessingError("OCR output is empty or exceeds the configured limit")
            searchable_pdf = destination.read_bytes()
            if not searchable_pdf.startswith(b"%PDF-"):
                raise PDFOCRProcessingError("OCR engine produced an invalid PDF")
            return searchable_pdf
