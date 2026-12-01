# Supabase knowledge RPC contracts

The API repository uses the following tenant-scoped RPC contracts. The migration is additive and is designed against the verified current knowledge_documents and knowledge_chunks schema. It does not create or alter the canonical tables.

| RPC | Purpose | Authorization |
|---|---|---|
| create_knowledge_document | Create a pending document record with its private Storage object path and content hash | Authenticated owner/admin/manager/operator; active tenant role |
| begin_knowledge_document_ingestion | Transition an owned document to processing and return its organization ID | Document creator and permitted tenant role |
| fail_knowledge_document_ingestion | Persist a failed state after an ingestion error | Document creator and permitted tenant role |
| replace_knowledge_document_chunks | Validate and atomically replace all chunks, then mark the document ready | Document creator and permitted tenant role |
| search_knowledge_chunks_v2 | Dense cosine retrieval over ready chunks with optional document filter | Active organization member |

The lexical search contract is defined in the adjacent multilingual normalization migration.

## Chunk replacement invariants

- Input must be a JSON array with 1–5000 chunks.
- Every chunk has a unique non-negative ordinal, non-empty content, non-negative token count, object metadata and a valid vector.
- Vector dimensions must match the database column typmod.
- Existing chunks are deleted only after the entire replacement payload has passed validation.
- Chunk deletion, insertion and the document's transition to ready occur in one database transaction.
- Any invalid row or SQL error rolls back the replacement and preserves the previous committed chunks.

## pgvector schema

The canonical Supabase project has the vector extension in the extensions schema. Dense RPC signatures and search paths explicitly use extensions.vector, extensions.vector_dims and the extension operator namespace. The CI PostgreSQL service uses the pgvector image and installs the extension into the same schema.

## Validation boundary

The GitHub workflow applies the migration and runs lifecycle, atomicity, dense retrieval, lexical retrieval, Persian/Arabic normalization and cross-tenant result tests against a disposable PostgreSQL database. This is not permission to apply the migration to the canonical Supabase project. The missing baseline migration sources must still be recovered and the complete migration chain replayed on a disposable Supabase-compatible instance before production rollout.
