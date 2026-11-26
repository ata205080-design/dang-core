from __future__ import annotations

from html.parser import HTMLParser
from typing import ClassVar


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
            self.parts.append("\\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._IGNORED_TAGS and self._ignored_depth:
            self._ignored_depth -= 1
        elif not self._ignored_depth and tag in self._BLOCK_TAGS:
            self.parts.append("\\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self.parts.append(data)


class DocumentTextExtractor:
    """Extract normalized UTF-8 text from explicitly supported text formats."""

    SUPPORTED_TYPES: ClassVar[dict[str, str]] = {
        "text/plain": "text",
        "text/markdown": "text",
        "text/x-markdown": "text",
        "text/html": "html",
    }

    def __init__(self, *, max_bytes: int = 20 * 1024 * 1024) -> None:
        if max_bytes < 1:
            raise ValueError("Maximum document size must be positive")
        self._max_bytes = max_bytes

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

        normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
        if not normalized_type:
            suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            normalized_type = {
                "txt": "text/plain",
                "md": "text/markdown",
                "markdown": "text/markdown",
                "html": "text/html",
                "htm": "text/html",
            }.get(suffix, "")

        extraction_mode = self.SUPPORTED_TYPES.get(normalized_type)
        if extraction_mode is None:
            raise ValueError(
                f"Unsupported document content type: {normalized_type or 'unknown'}"
            )

        try:
            decoded = content.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError("Document must be valid UTF-8 text") from exc
        if "\\x00" in decoded:
            raise ValueError("Binary content is not supported by this extractor")

        if extraction_mode == "html":
            parser = _VisibleTextParser()
            parser.feed(decoded)
            parser.close()
            decoded = "".join(parser.parts)

        lines = [
            line.strip()
            for line in decoded.replace("\\r\\n", "\\n")
            .replace("\\r", "\\n")
            .split("\\n")
        ]
        normalized = "\\n".join(line for line in lines if line)
        if not normalized:
            raise ValueError("Document contains no extractable text")
        return normalized
