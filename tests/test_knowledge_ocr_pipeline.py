from uuid import uuid4

import pytest

from dang.knowledge.contracts import KnowledgeSearchResult
from dang.knowledge.ingestion import KnowledgeIngestionPipeline, TokenAwareChunker


class CharacterCodec:
    def encode(self, text):
        return [ord(char) for char in text]

    def decode(self, tokens):
        return "".join(chr(token) for token in tokens)


class OrderedScanner:
    def __init__(self, events):
        self.events = events

    async def scan(self, content):
        self.events.append(("scan", content))


class OrderedOCR:
    def __init__(self, events, *, output=b"%PDF-1.7 searchable"):
        self.events = events
        self.output = output

    async def process(self, content):
        self.events.append(("ocr", content))
        return self.output


class OrderedExtractor:
    def __init__(self, events):
        self.events = events

    def extract(self, *, content, filename, content_type=None):
        self.events.append(("extract", content))
        return "OCR extracted text" if b"searchable" in content else "digital text"


class OrderedEmbeddings:
    def __init__(self, events):
        self.events = events

    async def embed_documents(self, texts):
        self.events.append(("embed", tuple(texts)))
        return [[0.1, 0.2] for _ in texts]


class OrderedRepository:
    def __init__(self, events):
        self.events = events

    async def replace_document_chunks(self, **kwargs):
        self.events.append(("persist", kwargs))


def build_pipeline(events, *, ocr=None):
    return KnowledgeIngestionPipeline(
        extractor=OrderedExtractor(events),
        chunker=TokenAwareChunker(
            tokenizer=CharacterCodec(),
            chunk_tokens=100,
            overlap_tokens=0,
        ),
        embeddings=OrderedEmbeddings(events),
        repository=OrderedRepository(events),
        embedding_dimensions=2,
        malware_scanner=OrderedScanner(events),
        pdf_ocr=ocr,
    )


@pytest.mark.asyncio
async def test_pdf_ingestion_orders_malware_scan_before_ocr_and_persistence():
    events = []
    pipeline = build_pipeline(events, ocr=OrderedOCR(events))
    await pipeline.ingest(
        organization_id=uuid4(),
        document_id=uuid4(),
        filename="scanned-policy.pdf",
        content=b"%PDF-1.7 original",
        content_type="application/pdf",
    )

    assert [name for name, _ in events] == [
        "scan",
        "ocr",
        "extract",
        "embed",
        "persist",
    ]
    assert events[2][1] == b"%PDF-1.7 searchable"


@pytest.mark.asyncio
async def test_ocr_failure_stops_extraction_embedding_and_persistence():
    class BrokenOCR:
        async def process(self, content):
            raise RuntimeError("OCR unavailable")

    events = []
    pipeline = build_pipeline(events, ocr=BrokenOCR())
    with pytest.raises(RuntimeError, match="OCR unavailable"):
        await pipeline.ingest(
            organization_id=uuid4(),
            document_id=uuid4(),
            filename="scanned-policy.pdf",
            content=b"%PDF-1.7 original",
            content_type="application/pdf",
        )
    assert [name for name, _ in events] == ["scan"]


@pytest.mark.asyncio
async def test_non_pdf_document_does_not_invoke_pdf_ocr():
    events = []
    pipeline = build_pipeline(events, ocr=OrderedOCR(events))
    await pipeline.ingest(
        organization_id=uuid4(),
        document_id=uuid4(),
        filename="policy.txt",
        content=b"plain text",
        content_type="text/plain",
    )
    assert [name for name, _ in events] == [
        "scan",
        "extract",
        "embed",
        "persist",
    ]
