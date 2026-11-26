# Knowledge Ingestion Pipeline

The API owns extraction, token-aware chunking, embedding generation and retrieval orchestration. n8n may trigger ingestion workflows, but it does not own parsing, chunk boundaries, tenant authorization or document readiness.

## Supported extraction formats

The initial built-in extractor accepts UTF-8 plain text, Markdown and HTML. HTML script, style, SVG and noscript contents are discarded. PDF, DOCX, spreadsheets, images and OCR require dedicated extractors and are rejected rather than misread as text.

Uploads are size-limited before decoding. Invalid UTF-8, binary payloads and empty extracted documents fail before persistence.

## Chunking

Chunk boundaries are measured with an injected tokenizer codec. The default target is 700 tokens with 120-token overlap. The service does not approximate tokens with characters or whitespace splitting. The deployment must supply a codec matching the selected embedding model's tokenizer.

## Embeddings

The TEI adapter batches inputs to `/embed`, validates vector count, dimensions and finite numeric values. The configured dimension must match the database vector column. The current default is 1024 for the selected BGE-M3 evaluation profile; it is not proof that a model endpoint is deployed.

## Persistence contract

`KnowledgeIngestionRepository.replace_document_chunks` must perform chunk replacement and the document-ready transition atomically, scoped by both organization and document IDs. It must not mark a document ready if any extraction, chunking, embedding or persistence step fails.

A concrete Supabase adapter and schema migration are intentionally blocked until the authoritative baseline migration defining `knowledge_documents` and `knowledge_chunks` is recovered. No canonical database writes or migrations are performed by this module.
