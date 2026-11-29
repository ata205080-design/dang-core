import asyncio
import io
import json
import threading
import time
import zipfile
from uuid import uuid4

import httpx
import pytest
from docx import Document
from openpyxl import Workbook

from dang.knowledge.embeddings import TextEmbeddingInferenceProvider
from dang.knowledge.extractors import DocumentTextExtractor
from dang.knowledge.ingestion import KnowledgeIngestionPipeline, TokenAwareChunker
from dang.knowledge.ocr import ImageOCRDocumentTextExtractor


class CharacterCodec:
    def encode(self, text):
        return [ord(char) for char in text]

    def decode(self, tokens):
        return "".join(chr(token) for token in tokens)


class OffsetCharacterCodec(CharacterCodec):
    def encode_with_offsets(self, text):
        return self.encode(text), [(index, index + 1) for index in range(len(text))]


class EmbeddingsFake:
    async def embed_documents(self, texts):
        return [[0.01] * 4 for _ in texts]


class RepositoryFake:
    def __init__(self):
        self.calls = []

    async def replace_document_chunks(self, **kwargs):
        self.calls.append(kwargs)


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



@pytest.mark.asyncio
async def test_ingestion_persists_open_vocabulary_language_metadata_without_rewriting_text():
    class LanguageDetectorFake:
        async def detect(self, text):
            from types import SimpleNamespace
            assert "在庫管理" in text
            return SimpleNamespace(
                primary_language="de",
                language_tags=("de", "ja"),
                script_names=("Latin", "Han", "Hiragana"),
                is_mixed=True,
                confidence=0.96,
                status="detected",
                sampled=False,
            )

    source = "Betriebsanleitung und 在庫管理の手順."
    repository = RepositoryFake()
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(tokenizer=CharacterCodec(), chunk_tokens=128, overlap_tokens=8),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
        language_detector=LanguageDetectorFake(),
    )
    result = await pipeline.ingest(
        organization_id=uuid4(),
        document_id=uuid4(),
        filename="mixed.txt",
        content=source.encode("utf-8"),
        content_type="text/plain",
    )

    assert result.language_tags == ("de", "ja")
    persisted = repository.calls[0]["chunks"]
    assert "".join(item["content"] for item in persisted).strip() == source
    assert persisted[0]["metadata"]["language_primary"] == "de"
    assert persisted[0]["metadata"]["language_tags"] == ["de", "ja"]
    assert persisted[0]["metadata"]["is_mixed_language"] is True
    assert persisted[0]["metadata"]["source_text_preserved"] is True



def test_offset_chunker_never_splits_combining_marks_or_emoji_joiner_sequences():
    import unicodedata

    text = (
        "Intro e\u0301 text "
        "👨‍👩‍👧‍👦 family "
        "🇩🇪 flag "
        "日本語の文章。"
    ) * 4
    chunks = TokenAwareChunker(
        tokenizer=OffsetCharacterCodec(),
        chunk_tokens=18,
        overlap_tokens=3,
    ).split(text)

    assert len(chunks) > 1
    for chunk in chunks:
        assert not chunk.content.endswith("\u200d")
        assert not unicodedata.combining(chunk.content[0])
        assert chunk.content



@pytest.mark.asyncio
async def test_image_malware_scan_runs_before_ocr_and_persistence():
    content = b"untrusted image bytes"
    scanner = ScannerFake(RuntimeError("malware scan unavailable"))
    repository = RepositoryFake()

    class OCRMustNotRun:
        def extract_image(self, *args, **kwargs):
            pytest.fail("Image OCR must not run before malware scanning succeeds")

    pipeline = KnowledgeIngestionPipeline(
        extractor=ImageOCRDocumentTextExtractor(ocr_provider=OCRMustNotRun()),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(), chunk_tokens=12, overlap_tokens=2
        ),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
        malware_scanner=scanner,
    )

    with pytest.raises(RuntimeError, match="malware scan unavailable"):
        await pipeline.ingest(
            organization_id=uuid4(),
            document_id=uuid4(),
            filename="scan.png",
            content=content,
            content_type="image/png",
        )

    assert scanner.calls == [content]
    assert repository.calls == []



@pytest.mark.asyncio
async def test_ingestion_bounds_concurrent_document_extraction_threads():
    class TrackingExtractor:
        def __init__(self):
            self.lock = threading.Lock()
            self.active = 0
            self.max_active = 0

        def extract(self, *, content, filename, content_type=None):
            with self.lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            try:
                time.sleep(0.03)
                return "bounded extraction test content"
            finally:
                with self.lock:
                    self.active -= 1

    extractor = TrackingExtractor()
    repository = RepositoryFake()
    pipeline = KnowledgeIngestionPipeline(
        extractor=extractor,
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(), chunk_tokens=128, overlap_tokens=8
        ),
        embeddings=EmbeddingsFake(),
        repository=repository,
        embedding_dimensions=4,
        max_concurrent_extractions=2,
    )

    await asyncio.gather(
        *(
            pipeline.ingest(
                organization_id=uuid4(),
                document_id=uuid4(),
                filename=f"document-{index}.txt",
                content=b"bounded worker test",
                content_type="text/plain",
            )
            for index in range(6)
        )
    )

    assert extractor.max_active == 2
    assert len(repository.calls) == 6


def test_ingestion_rejects_unsafe_extraction_concurrency_limit():
    with pytest.raises(ValueError, match="between 1 and 4"):
        KnowledgeIngestionPipeline(
            extractor=DocumentTextExtractor(),
            chunker=TokenAwareChunker(
                tokenizer=CharacterCodec(), chunk_tokens=12, overlap_tokens=2
            ),
            embeddings=EmbeddingsFake(),
            repository=RepositoryFake(),
            max_concurrent_extractions=5,
        )



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filename", "content_type", "image_format"),
    [
        ("inventory.jpg", "image/jpeg", "JPEG"),
        ("inventory.jpeg", "image/jpeg", "JPEG"),
        ("inventory.png", "image/png", "PNG"),
    ],
)
async def test_image_ocr_text_flows_through_scan_chunk_embedding_and_persistence(
    filename, content_type, image_format
):
    from PIL import Image

    image_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(image_buffer, format=image_format)
    image_bytes = image_buffer.getvalue()
    events = []

    class OrderedScanner:
        async def scan(self, content):
            events.append(("scan", content))

    class OCRFake:
        def extract_image(self, content, *, languages, expected_format=None):
            events.append(("ocr", content, languages, expected_format))
            return "Inventory item: کابل شبکه Cat6"

    class TrackingEmbeddings:
        async def embed_documents(self, texts):
            events.append(("embed", list(texts)))
            return [[0.01] * 4 for _ in texts]

    repository = RepositoryFake()

    class TrackingRepository(RepositoryFake):
        async def replace_document_chunks(self, **kwargs):
            events.append(("persist", kwargs))
            await super().replace_document_chunks(**kwargs)

    repository = TrackingRepository()
    pipeline = KnowledgeIngestionPipeline(
        extractor=ImageOCRDocumentTextExtractor(
            ocr_provider=OCRFake(),
            ocr_languages="eng+fas+ara",
        ),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(), chunk_tokens=128, overlap_tokens=8
        ),
        embeddings=TrackingEmbeddings(),
        repository=repository,
        embedding_dimensions=4,
        malware_scanner=OrderedScanner(),
    )

    result = await pipeline.ingest(
        organization_id=uuid4(),
        document_id=uuid4(),
        filename=filename,
        content=image_bytes,
        content_type=content_type,
    )

    assert result.chunk_count == 1
    assert [event[0] for event in events] == ["scan", "ocr", "embed", "persist"]
    assert events[1][2:] == ("eng+fas+ara", image_format)
    persisted_text = repository.calls[0]["chunks"][0]["content"]
    assert persisted_text == "Inventory item: کابل شبکه Cat6"


@pytest.mark.asyncio
async def test_embedding_failure_never_persists_partial_document_chunks():
    class FailingEmbeddings:
        async def embed_documents(self, texts):
            raise RuntimeError("embedding provider unavailable")

    repository = RepositoryFake()
    pipeline = KnowledgeIngestionPipeline(
        extractor=DocumentTextExtractor(),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(), chunk_tokens=128, overlap_tokens=8
        ),
        embeddings=FailingEmbeddings(),
        repository=repository,
        embedding_dimensions=4,
    )

    with pytest.raises(RuntimeError, match="embedding provider unavailable"):
        await pipeline.ingest(
            organization_id=uuid4(),
            document_id=uuid4(),
            filename="handbook.txt",
            content=b"Embedding must finish before any chunk is published.",
            content_type="text/plain",
        )

    assert repository.calls == []


@pytest.mark.asyncio
async def test_cancellation_during_threaded_extraction_never_reaches_embedding_or_persistence():
    extraction_started = threading.Event()
    extraction_release = threading.Event()
    extraction_finished = threading.Event()
    embedding_calls = []

    class BlockingExtractor:
        def extract(self, *, content, filename, content_type=None):
            extraction_started.set()
            try:
                if not extraction_release.wait(timeout=3):
                    raise TimeoutError("test extraction release timed out")
                return "extracted content"
            finally:
                extraction_finished.set()

    class TrackingEmbeddings:
        async def embed_documents(self, texts):
            embedding_calls.append(list(texts))
            return [[0.01] * 4 for _ in texts]

    repository = RepositoryFake()
    pipeline = KnowledgeIngestionPipeline(
        extractor=BlockingExtractor(),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(), chunk_tokens=128, overlap_tokens=8
        ),
        embeddings=TrackingEmbeddings(),
        repository=repository,
        embedding_dimensions=4,
    )

    task = asyncio.create_task(
        pipeline.ingest(
            organization_id=uuid4(),
            document_id=uuid4(),
            filename="slow-extraction.txt",
            content=b"slow extraction",
            content_type="text/plain",
        )
    )
    assert await asyncio.to_thread(extraction_started.wait, 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    extraction_release.set()
    assert await asyncio.to_thread(extraction_finished.wait, 2)
    assert embedding_calls == []
    assert repository.calls == []
