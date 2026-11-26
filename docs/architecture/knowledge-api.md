# Knowledge API

The authenticated API exposes document ingestion and hybrid retrieval under /v1/knowledge.

Document ingestion accepts a raw request body and a filename query parameter. It enforces a configured maximum upload size before claiming a document, rejects path-like filenames, and requires a valid bearer token. The database claims a pending or failed document and returns its organization ID; the API never accepts a tenant ID from the upload payload. Extraction, chunking, embedding, and atomic persistence then run through the injected KnowledgeRuntime.

If processing fails after the claim, the API attempts to mark the document failed. Provider and processing details are not returned to the caller. The document must be created separately and be in pending or failed state before ingestion.

Search accepts an organization ID, query, optional document ID, and bounded result count. The database validates membership using the forwarded user token. The API returns chunk references, text, metadata, scores, and degraded retrieval channels.

Runtime construction is explicit. No model endpoint, tokenizer path, or provider credentials are silently guessed; deployments must inject a configured KnowledgeRuntime.
