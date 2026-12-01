from __future__ import annotations

import csv
from html.parser import HTMLParser
import io
import stat
from typing import ClassVar, Protocol
import zipfile

from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from pypdf import PdfReader


class ImageTextOCRProvider(Protocol):
    def extract_image(self, content: bytes, *, suffix: str, languages: str) -> str: ...


class _VisibleTextParser(HTMLParser):
    _BLOCK_TAGS: ClassVar[set[str]] = {
        "address", "article", "aside", "blockquote", "br", "dd", "div", "dl",
        "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
        "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol",
        "p", "pre", "section", "table", "td", "th", "tr", "ul",
    }
    _IGNORED_TAGS: ClassVar[set[str]] = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._IGNORED_TAGS:
            self._ignored_depth += 1
        elif not self._ignored_depth and tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._IGNORED_TAGS and self._ignored_depth:
            self._ignored_depth -= 1
        elif not self._ignored_depth and tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self.parts.append(data)


class DocumentTextExtractor:
    """Extract bounded, normalized text from supported business document formats."""

    _DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    _XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    _PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    SUPPORTED_TYPES: ClassVar[dict[str, tuple[str, ...]]] = {
        ".txt": ("text/plain",),
        ".log": ("text/plain",),
        ".md": ("text/markdown", "text/x-markdown"),
        ".html": ("text/html",),
        ".htm": ("text/html",),
        ".csv": ("text/csv", "application/csv"),
        ".pdf": ("application/pdf",),
        ".docx": (_DOCX_MIME,),
        ".xlsx": (_XLSX_MIME,),
        ".pptx": (_PPTX_MIME,),
        ".jpg": ("image/jpeg",),
        ".jpeg": ("image/jpeg",),
        ".png": ("image/png",),
    }

    def __init__(
        self,
        *,
        max_bytes: int = 20 * 1024 * 1024,
        max_expanded_bytes: int = 100 * 1024 * 1024,
        max_output_chars: int = 20 * 1024 * 1024,
        image_ocr_provider: ImageTextOCRProvider | None = None,
        ocr_languages: str = "eng+fas+ara",
    ) -> None:
        if min(max_bytes, max_expanded_bytes, max_output_chars) < 1:
            raise ValueError("Document extraction limits must be positive")
        self._max_bytes = max_bytes
        self._max_expanded_bytes = max_expanded_bytes
        self._max_output_chars = max_output_chars
        if not ocr_languages.strip():
            raise ValueError("OCR language configuration is required")
        self._image_ocr_provider = image_ocr_provider
        self._ocr_languages = ocr_languages

    def extract(
        self,
        *,
        content: bytes,
        filename: str,
        content_type: str | None = None,
    ) -> str:
        if not content:
            raise ValueError("Document content cannot be empty")
        if len(content) > self._max_bytes:
            raise ValueError("Document exceeds the configured size limit")
        suffix = self._suffix(filename)
        supported_mimes = self.SUPPORTED_TYPES.get(suffix)
        if supported_mimes is None:
            raise ValueError(f"Unsupported document format: {suffix or 'unknown'}")

        normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
        if (
            normalized_type
            and normalized_type != "application/octet-stream"
            and normalized_type not in supported_mimes
        ):
            raise ValueError("Unsupported or mismatched document content type")

        if suffix in {".txt", ".log", ".md"}:
            text = self._extract_utf8(content)
        elif suffix in {".html", ".htm"}:
            text = self._extract_html(content)
        elif suffix == ".csv":
            text = self._extract_csv(content)
        elif suffix == ".pdf":
            text = self._extract_pdf(content)
        elif suffix == ".docx":
            text = self._extract_docx(content)
        elif suffix == ".xlsx":
            text = self._extract_xlsx(content)
        elif suffix == ".pptx":
            text = self._extract_pptx(content)
        elif suffix in {".jpg", ".jpeg", ".png"}:
            text = self._extract_image(content, suffix=suffix)
        else:
            raise ValueError(f"Unsupported document format: {suffix}")

        normalized = self._normalize(text)
        if not normalized:
            raise ValueError("Document contains no extractable text")
        if len(normalized) > self._max_output_chars:
            raise ValueError("Extracted document text exceeds the configured output limit")
        return normalized

    @staticmethod
    def _suffix(filename: str) -> str:
        if not filename or "/" in filename or "\\" in filename or "\x00" in filename:
            raise ValueError("Invalid document filename")
        return f".{filename.rsplit('.', 1)[-1].lower()}" if "." in filename else ""

    def _extract_utf8(self, content: bytes) -> str:
        decoded = self._decode_utf8(content)
        if "\x00" in decoded:
            raise ValueError("Binary content is not supported by the text extractor")
        return decoded

    def _extract_html(self, content: bytes) -> str:
        parser = _VisibleTextParser()
        try:
            parser.feed(self._decode_utf8(content))
            parser.close()
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("Document contains invalid HTML text") from exc
        return "".join(parser.parts)

    def _extract_csv(self, content: bytes) -> str:
        decoded = self._decode_utf8(content)
        if "\x00" in decoded:
            raise ValueError("CSV contains binary data")
        reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
        lines: list[str] = []
        output_chars = 0
        try:
            for row_index, row in enumerate(reader, start=1):
                if row_index > 10_000:
                    raise ValueError("CSV exceeds the maximum row count")
                if len(row) > 100:
                    raise ValueError("CSV exceeds the maximum column count")
                if any(len(cell) > 20_000 for cell in row):
                    raise ValueError("CSV cell exceeds the maximum length")
                values = [self._clean_cell(cell) for cell in row]
                if any(values):
                    line = " | ".join(values)
                    output_chars += len(line)
                    if output_chars > self._max_output_chars:
                        raise ValueError("CSV text exceeds the configured output limit")
                    lines.append(line)
        except csv.Error as exc:
            raise ValueError("CSV document is malformed") from exc
        return "\n".join(lines)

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
            for page in reader.pages:
                page_text = page.extract_text() or ""
                output_chars += len(page_text)
                if output_chars > self._max_output_chars:
                    raise ValueError("PDF text exceeds the configured output limit")
                pages.append(page_text)
            return "\n".join(pages)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF document is malformed or unreadable") from exc

    def _validate_archive(self, content: bytes, *, required_member: str) -> None:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                if len(members) > 2000:
                    raise ValueError("Office document contains too many archive entries")
                expanded_size = 0
                compressed_size = 0
                for member in members:
                    if member.flag_bits & 0x1:
                        raise ValueError("Encrypted Office documents are not supported")
                    member_path = member.filename.replace("\\", "/")
                    if member_path.startswith("/") or ".." in member_path.split("/"):
                        raise ValueError("Office document contains an unsafe archive path")
                    if stat.S_ISLNK(member.external_attr >> 16):
                        raise ValueError("Office document contains a symbolic link")
                    expanded_size += member.file_size
                    compressed_size += member.compress_size
                    if member.file_size and not member.compress_size:
                        raise ValueError("Office document contains an invalid compressed entry")
                    if member.compress_size and member.file_size / member.compress_size > 200:
                        raise ValueError("Office document archive compression ratio is unsafe")
                    if expanded_size > self._max_expanded_bytes:
                        raise ValueError("Office document expands beyond the configured size limit")
                if compressed_size and expanded_size / compressed_size > 200:
                    raise ValueError("Office document total compression ratio is unsafe")
                if required_member not in archive.namelist():
                    raise ValueError("Unsupported or invalid Office document")
        except (OSError, zipfile.BadZipFile) as exc:
            raise ValueError("Unsupported or invalid Office document") from exc

    def _extract_docx(self, content: bytes) -> str:
        self._validate_archive(content, required_member="word/document.xml")
        try:
            document = Document(io.BytesIO(content))
            parts: list[str] = []
            output_chars = 0
            for paragraph in document.paragraphs:
                if paragraph.text.strip():
                    output_chars += len(paragraph.text)
                    if output_chars > self._max_output_chars:
                        raise ValueError("DOCX text exceeds the configured output limit")
                    parts.append(paragraph.text)
            for table in document.tables:
                for row in table.rows:
                    cells = [self._clean_cell(cell.text) for cell in row.cells]
                    if any(cells):
                        line = " | ".join(cells)
                        output_chars += len(line)
                        if output_chars > self._max_output_chars:
                            raise ValueError("DOCX text exceeds the configured output limit")
                        parts.append(line)
                    if len(parts) > 20_000:
                        raise ValueError("DOCX exceeds the maximum paragraph and row count")
            return "\n".join(parts)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("DOCX document is malformed or unreadable") from exc

    def _extract_xlsx(self, content: bytes) -> str:
        self._validate_archive(content, required_member="xl/workbook.xml")
        workbook = None
        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            if len(workbook.worksheets) > 20:
                raise ValueError("XLSX exceeds the maximum worksheet count")
            parts: list[str] = []
            total_cells = 0
            output_chars = 0
            for worksheet in workbook.worksheets:
                sheet_label = f"Sheet: {worksheet.title}"
                output_chars += len(sheet_label)
                parts.append(sheet_label)
                for row_index, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
                    if row_index > 10_000:
                        raise ValueError("XLSX exceeds the maximum row count per worksheet")
                    if len(row) > 100:
                        raise ValueError("XLSX exceeds the maximum column count")
                    total_cells += len(row)
                    if total_cells > 200_000:
                        raise ValueError("XLSX exceeds the maximum cell count")
                    values = [self._clean_cell(value) for value in row]
                    if any(values):
                        line = " | ".join(values)
                        output_chars += len(line)
                        if output_chars > self._max_output_chars:
                            raise ValueError("XLSX text exceeds the configured output limit")
                        parts.append(line)
            return "\n".join(parts)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("XLSX document is malformed or unreadable") from exc
        finally:
            if workbook is not None:
                workbook.close()

    def _extract_image(self, content: bytes, *, suffix: str) -> str:
        if self._image_ocr_provider is None:
            raise ValueError("Image OCR is not configured")
        result = self._image_ocr_provider.extract_image(
            content, suffix=suffix, languages=self._ocr_languages
        )
        if not result.strip():
            raise ValueError("Image contains no extractable text")
        return result
    def _extract_pptx(self, content: bytes) -> str:
        self._validate_archive(content, required_member="ppt/presentation.xml")
        try:
            presentation = Presentation(io.BytesIO(content))
            if len(presentation.slides) > 500:
                raise ValueError("PPTX exceeds the maximum slide count")
            parts: list[str] = []
            output_chars = 0
            shape_count = 0
            for slide_index, slide in enumerate(presentation.slides, start=1):
                slide_parts: list[str] = []
                for shape in slide.shapes:
                    shape_count += 1
                    if shape_count > 20_000:
                        raise ValueError("PPTX exceeds the maximum shape count")
                    if getattr(shape, "has_table", False):
                        for row in shape.table.rows:
                            cells = [self._clean_cell(cell.text) for cell in row.cells]
                            if any(cells):
                                slide_parts.append(" | ".join(cells))
                    elif getattr(shape, "has_text_frame", False):
                        value = shape.text.strip()
                        if value:
                            slide_parts.append(value)
                if slide_parts:
                    block = f"Slide {slide_index}\n" + "\n".join(slide_parts)
                    output_chars += len(block)
                    if output_chars > self._max_output_chars:
                        raise ValueError("PPTX text exceeds the configured output limit")
                    parts.append(block)
            return "\n".join(parts)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PPTX document is malformed or unreadable") from exc

    @staticmethod
    def _decode_utf8(content: bytes) -> str:
        try:
            return content.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("Document must be valid UTF-8 text") from exc

    @staticmethod
    def _clean_cell(value: object) -> str:
        if value is None:
            return ""
        return str(value).replace("\x00", "").replace("\r\n", " ").replace("\n", " ").strip()

    @staticmethod
    def _normalize(text: str) -> str:
        lines = [
            line.strip()
            for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        ]
        return "\n".join(line for line in lines if line)
