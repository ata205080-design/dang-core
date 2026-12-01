# Knowledge persistence and retrieval

## Tenant authorization

Knowledge RPCs use the verified user's Supabase access token in the Authorization header. The service key remains the PostgREST API key and does not replace user identity. The organization ID is resolved from the document row when ingestion is claimed; it is never trusted from an upload payload.

## Ingestion state machine

A document must already exist in knowledge_documents with status pending or failed. The API claims it through begin_knowledge_document_ingestion, which changes the status to processing only for a member with a content-management role. The worker extracts, chunks, and validates embeddings before calling replace_knowledge_document_chunks.

Chunk deletion, insertion, and transition to ready execute in one database transaction. Any SQL or vector cast error rolls back the complete replacement. On extraction or embedding failure, the API calls fail_knowledge_document_ingestion. A provider HTTP 200 alone never marks a document ready.

## Retrieval

Dense retrieval uses search_knowledge_chunks_v2; lexical retrieval uses search_knowledge_chunks_lexical. Both require the user's access token, enforce organization membership, filter to ready documents, and accept an optional document filter. The API combines both result sets using reciprocal-rank fusion and validates reranker output against the original candidate set.

Lexical search uses PostgreSQL's simple text-search configuration. It provides token-based matching without language-specific stemming. Persian and Arabic retrieval quality must be evaluated against a multilingual test corpus before acceptance.

## Deployment boundary

This migration is a source artifact only and has not been applied to the canonical Supabase project. Replay it on a disposable or staging database only after the missing baseline migration sources have been recovered and the full migration chain can be validated.
