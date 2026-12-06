# Knowledge file storage and upload API

Uploaded files are stored in the private Supabase Storage bucket dang-knowledge. Object paths follow the exact tenant/document/file shape: organization UUID / document UUID / filename. Storage policies permit upload and deletion only to active organization roles that can manage knowledge; read access is restricted to organization members. There is no public bucket policy and no upsert permission. The accepted image formats are JPEG/JPG and PNG; the additive image MIME migration preserves the existing document MIME allowlist and keeps the bucket private.

The API first uploads the object using the verified user access token, then creates the knowledge_documents row through a tenant-checked RPC. If row creation fails, the API attempts to delete the orphaned object. The document row stores a private object key, SHA-256 content hash, and bounded metadata. The ingestion pipeline then extracts and indexes the same uploaded bytes; the original file remains available for future retry or review.

The source migration provisions the bucket, policies, and document creation RPC. It has not been applied to the canonical Supabase project. The API uses the user token for both Storage and PostgREST so RLS and organization role checks remain effective.
