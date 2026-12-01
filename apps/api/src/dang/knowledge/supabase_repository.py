from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.contracts import (
    KnowledgeHit,
    KnowledgeRetrievalError,
    KnowledgeWorkerLease,
)

KNOWLEDGE_BUCKET = "dang-knowledge"


class SupabaseKnowledgeRepository:
    """Authenticated, tenant-scoped adapter for DANG knowledge RPCs and Storage."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    @staticmethod
    def _require_token(access_token: str | None) -> str:
        if not access_token or any(char.isspace() for char in access_token):
            raise ValueError("A verified user access token is required")
        return access_token

    @staticmethod
    def _rows(payload: Any) -> list[dict[str, Any]]:
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise ValueError("Supabase knowledge RPC returned an invalid row set")
        return payload

    @staticmethod
    def _hits(organization_id: UUID, rows: Sequence[dict[str, Any]]) -> list[KnowledgeHit]:
        hits: list[KnowledgeHit] = []
        for row in rows:
            metadata = row.get("metadata") or {}
            if not isinstance(metadata, dict):
                raise TypeError("Knowledge metadata must be an object")
            hits.append(KnowledgeHit(
                organization_id=organization_id,
                chunk_id=UUID(str(row["chunk_id"])),
                document_id=UUID(str(row["document_id"])),
                content=str(row["content"]),
                metadata=metadata,
                score=float(row.get("similarity") or 0.0),
            ))
        return hits

    async def create_document(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        title: str,
        source_uri: str,
        content_hash: str,
        metadata: dict[str, Any],
        access_token: str,
    ) -> UUID:
        result = await self._client.rpc(
            "create_knowledge_document",
            {
                "p_organization_id": str(organization_id),
                "p_document_id": str(document_id),
                "p_title": title,
                "p_source_uri": source_uri,
                "p_content_hash": content_hash,
                "p_metadata": metadata,
            },
            access_token=self._require_token(access_token),
        )
        try:
            created_id = UUID(str(result))
        except (TypeError, ValueError) as exc:
            raise ValueError("Supabase did not return a valid document ID") from exc
        if created_id != document_id:
            raise ValueError("Supabase returned an unexpected document ID")
        return created_id

    async def upload_document_file(
        self,
        *,
        object_path: str,
        content: bytes,
        content_type: str,
        access_token: str,
    ) -> None:
        await self._client.upload_storage_object(
            bucket=KNOWLEDGE_BUCKET,
            object_path=object_path,
            content=content,
            content_type=content_type,
            access_token=self._require_token(access_token),
        )

    async def delete_document_file(
        self,
        *,
        object_path: str,
        access_token: str,
    ) -> None:
        await self._client.delete_storage_object(
            bucket=KNOWLEDGE_BUCKET,
            object_path=object_path,
            access_token=self._require_token(access_token),
        )

    async def begin_document_ingestion(self, *, document_id: UUID, access_token: str) -> UUID:
        result = await self._client.rpc(
            "begin_knowledge_document_ingestion",
            {"p_document_id": str(document_id)},
            access_token=self._require_token(access_token),
        )
        try:
            return UUID(str(result))
        except (TypeError, ValueError) as exc:
            raise ValueError("Supabase did not return a valid organization ID") from exc

    async def fail_document_ingestion(self, *, document_id: UUID, access_token: str) -> bool:
        result = await self._client.rpc(
            "fail_knowledge_document_ingestion",
            {"p_document_id": str(document_id)},
            access_token=self._require_token(access_token),
        )
        return result is True

    async def get_ingestion_status(
        self, *, organization_id: UUID, document_id: UUID, access_token: str
    ) -> dict[str, Any]:
        result = await self._client.rpc(
            "get_knowledge_document_status",
            {
                "p_organization_id": str(organization_id),
                "p_document_id": str(document_id),
            },
            access_token=self._require_token(access_token),
        )
        rows = self._rows(result)
        if len(rows) != 1:
            raise LookupError("Knowledge document was not found")
        row = rows[0]
        document_status = row.get("document_status")
        job_status = row.get("job_status")
        attempts = row.get("attempts")
        if (
            document_status not in {"pending", "processing", "ready", "failed", "archived"}
            or job_status not in {None, "queued", "processing", "completed", "failed"}
            or isinstance(attempts, bool)
            or not isinstance(attempts, int)
            or attempts < 0
        ):
            raise ValueError("Supabase returned an invalid knowledge ingestion status")
        return {
            "document_id": str(UUID(str(row["document_id"]))),
            "document_status": document_status,
            "job_status": job_status,
            "attempts": attempts,
            "last_error_code": row.get("last_error_code"),
            "updated_at": row.get("updated_at"),
        }

    async def replace_document_chunks(
        self, *, organization_id: UUID, document_id: UUID, chunks: Sequence[dict],
        access_token: str | None = None,
        worker_lease: KnowledgeWorkerLease | None = None,
    ) -> None:
        if not 1 <= len(chunks) <= 5000:
            raise ValueError("Knowledge chunk batch must contain between 1 and 5000 items")
        if worker_lease is not None:
            if access_token is not None:
                raise ValueError("Worker chunk replacement must not use a user access token")
            result = await self._client.rpc(
                "replace_knowledge_document_chunks_from_worker",
                {
                    "p_job_id": str(worker_lease.job_id),
                    "p_lease_token": str(worker_lease.lease_token),
                    "p_chunks": list(chunks),
                },
            )
            if result is not True:
                raise RuntimeError("Knowledge worker lease is no longer valid")
            return
        await self._client.rpc(
            "replace_knowledge_document_chunks",
            {
                "p_organization_id": str(organization_id),
                "p_document_id": str(document_id),
                "p_chunks": list(chunks),
            },
            access_token=self._require_token(access_token),
        )

    async def search_dense(
        self, *, organization_id: UUID, embedding: Sequence[float], limit: int,
        document_id: UUID | None = None, access_token: str | None = None,
    ) -> Sequence[KnowledgeHit]:
        try:
            result = await self._client.rpc(
                "search_knowledge_chunks_v2",
                {
                    "p_organization_id": str(organization_id),
                    "p_query_embedding": list(embedding),
                    "p_match_count": limit,
                    "p_document_id": str(document_id) if document_id else None,
                },
                access_token=self._require_token(access_token),
            )
            return self._hits(organization_id, self._rows(result))
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise KnowledgeRetrievalError("Dense knowledge retrieval failed") from exc

    async def search_lexical(
        self, *, organization_id: UUID, query: str, limit: int,
        document_id: UUID | None = None, access_token: str | None = None,
    ) -> Sequence[KnowledgeHit]:
        try:
            result = await self._client.rpc(
                "search_knowledge_chunks_lexical",
                {
                    "p_organization_id": str(organization_id),
                    "p_query": query,
                    "p_match_count": limit,
                    "p_document_id": str(document_id) if document_id else None,
                },
                access_token=self._require_token(access_token),
            )
            return self._hits(organization_id, self._rows(result))
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise KnowledgeRetrievalError("Lexical knowledge retrieval failed") from exc
