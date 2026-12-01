import io
import json
import zipfile
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from docx import Document
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from dang.knowledge.embeddings import TextEmbeddingInferenceProvider
from dang.knowledge.extractors import DocumentTextExtractor
from dang.knowledge.ingestion import KnowledgeIngestionPipeline, TokenAwareChunker
from dang.knowledge.ocr import OCRDocumentTextExtractor, TesseractImageOCRProvider


class CharacterCodec:
    def encode(self, text):
        return [ord(char) for char in text]

    def decode(self, tokens):
        return "".join(chr(token) for token in tokens)


class EmbeddingsFake:
    async def embed_documents(self, texts):
        return [[0.01] * 4 for _ in texts]


class RepositoryFake:
    def __init__(self):
        self.calls = []

    async def replace_document_chunks(self, **kwargs):
        self.calls.append(kwargs)


class ImageOCRFake:
    def __init__(self):
        self.calls = []

    def extract_image(self, content, *, suffix, languages):
        self.calls.append((content, suffix, languages))
        return "Recognized image text"


class ScannerFake:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    async def scan(self, content):
        self.calls.append(content)
        if self.error:
            raise self.error


def test_extractor_normalizes_plain_text_and_markdown():
    extractor = DocumentTextExtractor()
    result = extractor.extract(
        content=b"\xef\xbb\xbf  First line  \r\n\r\n Second line ",
        filename="policy.md",
    )
    assert result == "First line\nSecond line"


def test_extractor_removes_non_visible_html_content():
    extractor = DocumentTextExtractor()
    result = extractor.extract(
        content=b"<h1>Policy</h1><script>ignore()</script><p>Keep this</p>",
        filename="policy.html",
    )
    assert result == "Policy\nKeep this"


def test_extractor_rejects_unsupported_binary_and_oversized_files():
    extractor = DocumentTextExtractor(max_bytes=8)
    with pytest.raises(ValueError, match="Unsupported"):
        extractor.extract(content=b"%PDF", filename="file.pdf")
    with pytest.raises(ValueError, match="size limit"):
        extractor.extract(content=b"123456789", filename="file.txt")


def test_csv_extractor_preserves_rows_and_unicode():
    extractor = DocumentTextExtractor()
    result = extractor.extract(
        content="name,department\nعلی,مالی\nSara,Finance\n".encode(),
        filename="staff.csv",
        content_type="text/csv",
    )
    assert result == "name | department\nعلی | مالی\nSara | Finance"


def test_docx_extractor_reads_paragraphs_and_tables():
    document = Document()
    document.add_paragraph("Company policy")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Role"
    table.cell(0, 1).text = "Owner"
    buffer = io.BytesIO()
    document.save(buffer)
    result = DocumentTextExtractor().extract(
        content=buffer.getvalue(),
        filename="policy.docx",
        content_type=DocumentTextExtractor._DOCX_MIME,
    )
    assert "Company policy" in result
    assert "Role | Owner" in result


def test_xlsx_extractor_reads_sheet_names_and_values():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Departments"
    sheet.append(["Name", "Count"])
    sheet.append(["Sales", 12])
    buffer = io.BytesIO()
    workbook.save(buffer)
    result = DocumentTextExtractor().extract(
        content=buffer.getvalue(),
        filename="departments.xlsx",
        content_type=DocumentTextExtractor._XLSX_MIME,
    )
    assert result == "Sheet: Departments\nName | Count\nSales | 12"


def test_pptx_extractor_reads_slide_text_and_tables():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    textbox = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
    textbox.text_frame.text = "Quarterly sales"
    table = slide.shapes.add_table(
        rows=2,
        cols=2,
        left=Inches(1),
        top=Inches(2),
        width=Inches(5),
        height=Inches(1),
    ).table
    table.cell(0, 0).text = "Region"
    table.cell(0, 1).text = "Revenue"
    table.cell(1, 0).text = "Europe"
    table.cell(1, 1).text = "125"

    buffer = io.BytesIO()
    presentation.save(buffer)
    result = DocumentTextExtractor().extract(
        content=buffer.getvalue(),
        filename="quarterly-report.pptx",
        content_type=DocumentTextExtractor._PPTX_MIME,
    )

    assert "Slide 1" in result
    assert "Quarterly sales" in result
    assert "Region | Revenue" in result
    assert "Europe | 125" in result


def test_pptx_extractor_rejects_mismatched_content_type():
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[6])
    buffer = io.BytesIO()
    presentation.save(buffer)

    with pytest.raises(ValueError, match="mismatched"):
        DocumentTextExtractor().extract(
            content=buffer.getvalue(),
            filename="report.pptx",
            content_type="application/pdf",
        )


@pytest.mark.parametrize(
    ("image_format", "filename", "content_type", "suffix"),
    [
        ("PNG", "notice.png", "image/png", ".png"),
        ("JPEG", "notice.jpg", "image/jpeg", ".jpg"),
        ("JPEG", "notice.jpeg", "image/jpeg", ".jpeg"),
    ],
)
def test_image_ocr_extractor_supports_jpeg_and_png(
    image_format, filename, content_type, suffix
):
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), "white").save(buffer, format=image_format)
    content = buffer.getvalue()
    provider = ImageOCRFake()
    extractor = DocumentTextExtractor(
        image_ocr_provider=provider, ocr_languages="eng+fas"
    )
    result = extractor.extract(content=content, filename=filename, content_type=content_type)
    assert result == "Recognized image text"
    assert provider.calls == [(content, suffix, "eng+fas")]


def test_image_ocr_extractor_rejects_mismatched_content_type():
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), "white").save(buffer, format="PNG")
    extractor = OCRDocumentTextExtractor(
        ocr_provider=None, image_ocr_provider=ImageOCRFake()
    )
    with pytest.raises(ValueError, match="mismatched"):
        extractor.extract(
            content=buffer.getvalue(), filename="notice.png", content_type="image/jpeg"
        )


def test_tesseract_image_ocr_rejects_filename_magic_mismatch(monkeypatch):
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")
    buffer = io.BytesIO()
    Image.new("RGB", (32, 24), "white").save(buffer, format="JPEG")
    provider = TesseractImageOCRProvider()
    with pytest.raises(ValueError, match="filename extension"):
        provider.extract_image(buffer.getvalue(), suffix=".png", languages="eng")


def test_tesseract_image_ocr_enforces_pixel_limit_before_subprocess(monkeypatch):
    monkeypatch.setattr("dang.knowledge.ocr.shutil.which", lambda _: "/usr/bin/tesseract")
    buffer = io.BytesIO()
    Image.new("RGB", (1001, 1000), "white").save(buffer, format="PNG")
    provider = TesseractImageOCRProvider(max_pixels=1_000_000)
    with pytest.raises(ValueError, match="pixel limit"):
        provider.extract_image(buffer.getvalue(), suffix=".png", languages="eng")


def test_office_extractor_rejects_high_compression_ratio_archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "A" * 500_000)
    extractor = DocumentTextExtractor()
    with pytest.raises(ValueError, match="compression ratio"):
        extractor.extract(content=buffer.getvalue(), filename="malicious.docx")


def test_extractor_rejects_mismatched_content_type():
    extractor = DocumentTextExtractor()
    with pytest.raises(ValueError, match="mismatched"):
        extractor.extract(
            content=b"policy",
            filename="policy.txt",
            content_type="application/pdf",
        )


def test_token_chunker_respects_limit_and_overlap():
    chunker = TokenAwareChunker(
        tokenizer=CharacterCodec(),
        chunk_tokens=10,
        overlap_tokens=2,
    )
    chunks = chunker.split("abcdefghijklmnopqrstuvwxyz")
    assert [chunk.token_count for chunk in chunks] == [10, 10, 10]
    assert chunks[0].content[-2:] == chunks[1].content[:2]
    assert chunks[-1].ordinal == 2


@pytest.mark.asyncio
async def test_ingestion_persists_only_after_all_embeddings_are_ready():
    organization_id, document_id = uuid4(), uuid4()
    repository = RepositoryFake()
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(), chunk_tokens=12, overlap_tokens=2
        ),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
    )
    result = await pipeline.ingest(
        organization_id=organization_id,
        document_id=document_id,
        filename="handbook.txt",
        content=b"Company handbook content for all employees.",
        content_type="text/plain",
    )
    assert result.organization_id == organization_id
    assert result.document_id == document_id
    assert result.chunk_count > 1
    persisted = repository.calls[0]
    assert persisted["organization_id"] == organization_id
    assert persisted["document_id"] == document_id
    assert len(persisted["chunks"]) == result.chunk_count
    assert all(len(item["embedding"]) == 4 for item in persisted["chunks"])


@pytest.mark.asyncio
async def test_ingestion_scans_before_extraction_embedding_and_persistence():
    repository = RepositoryFake()
    scanner = ScannerFake(ValueError("Malware detected"))
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(tokenizer=CharacterCodec(), chunk_tokens=12, overlap_tokens=2),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
        malware_scanner=scanner,
    )
    with pytest.raises(ValueError, match="Malware detected"):
        await pipeline.ingest(
            organization_id=uuid4(),
            document_id=uuid4(),
            filename="handbook.txt",
            content=b"possibly malicious content",
        )
    assert scanner.calls == [b"possibly malicious content"]
    assert repository.calls == []


@pytest.mark.asyncio
async def test_ingestion_fails_closed_when_malware_scanner_is_unavailable():
    repository = RepositoryFake()
    scanner = ScannerFake(RuntimeError("scanner unavailable"))
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(tokenizer=CharacterCodec(), chunk_tokens=12, overlap_tokens=2),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
        malware_scanner=scanner,
    )
    with pytest.raises(RuntimeError, match="scanner unavailable"):
        await pipeline.ingest(
            organization_id=uuid4(),
            document_id=uuid4(),
            filename="handbook.txt",
            content=b"content",
        )
    assert repository.calls == []


@pytest.mark.asyncio
async def test_ingestion_rejects_zero_uuid_tenant_or_document():
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(tokenizer=CharacterCodec(), chunk_tokens=12, overlap_tokens=2),
        embeddings=EmbeddingsFake(),
        repository=RepositoryFake(),
        embedding_dimensions=4,
    )
    with pytest.raises(ValueError, match="non-zero UUIDs"):
        await pipeline.ingest(
            organization_id=uuid4().int and __import__("uuid").UUID(int=0),
            document_id=uuid4(),
            filename="handbook.txt",
            content=b"content",
        )


@pytest.mark.asyncio
async def test_tei_adapter_batches_document_embeddings():
    async def handler(request):
        payload = json.loads(request.content)
        return httpx.Response(
            200,
            json=[[0.2, 0.3, 0.4, 0.5] for _ in payload["inputs"]],
        )

    provider = TextEmbeddingInferenceProvider(
        base_url="http://localhost:8080",
        dimensions=4,
        batch_size=2,
        transport=httpx.MockTransport(handler),
    )
    vectors = await provider.embed_documents(["one", "two", "three"])
    assert len(vectors) == 3
    assert all(len(vector) == 4 for vector in vectors)


class LanguageDetectorFake:
    async def detect(self, text):
        assert "متن فارسی" in text
        return SimpleNamespace(
            primary_language="fa",
            language_tags=("fa", "en"),
            script_names=("Arabic", "Latin"),
            is_mixed=True,
            confidence=0.93,
            status="detected",
            sampled=False,
        )


@pytest.mark.asyncio
async def test_ingestion_persists_language_metadata_without_rewriting_source_text():
    repository = RepositoryFake()
    source_text = "متن فارسی و English برای آزمایش"
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(),
            chunk_tokens=100,
            overlap_tokens=0,
        ),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
        language_detector=LanguageDetectorFake(),
    )

    result = await pipeline.ingest(
        organization_id=uuid4(),
        document_id=uuid4(),
        filename="multilingual.txt",
        content=source_text.encode("utf-8"),
        content_type="text/plain",
    )

    assert result.language_tags == ("fa", "en")
    persisted = repository.calls[0]["chunks"]
    assert len(persisted) == 1
    assert persisted[0]["content"] == source_text
    assert persisted[0]["metadata"] == {
        "language_primary": "fa",
        "language_tags": ["fa", "en"],
        "script_names": ["Arabic", "Latin"],
        "is_mixed_language": True,
        "language_confidence": 0.93,
        "language_detection_status": "detected",
        "language_sampled": False,
        "source_text_preserved": True,
    }
