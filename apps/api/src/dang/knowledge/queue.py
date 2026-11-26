from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient


@dataclass(frozen=True)
class KnowledgeIngestionJob:
    job_id: UUID
    organization_id: UUID
    document_id: UUID
    source_uri: str
    title: str
    metadata: dict[str, Any]
    lease_token: UUID
    attempts: int


class SupabaseKnowledgeIngestionQueue:
    """Tenant-aware enqueue adapter and trusted worker queue client."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    async def enqueue(
        self, *, organization_id: UUID, document_id: UUID, access_token: str
    ) -> UUID:
        if not access_token or any(char.isspace() for char in access_token):
            raise ValueError("A verified user access token is required")
        result = await self._client.rpc(
            "enqueue_knowledge_ingestion",
            {
                "p_organization_id": str(organization_id),
                "p_document_id": str(document_id),
            },
            access_token=access_token,
        )
        try:
            job_id = UUID(str(result))
        except (TypeError, ValueError) as exc:
            raise ValueError("Supabase did not return a valid ingestion job ID") from exc
        if job_id.int == 0:
            raise ValueError("Supabase returned an invalid ingestion job ID")
        return job_id

    @staticmethod
    def _parse_jobs(payload: Any) -> list[KnowledgeIngestionJob]:
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise ValueError("Supabase returned an invalid ingestion job batch")
        jobs: list[KnowledgeIngestionJob] = []
        for row in payload:
            try:
                organization_id = UUID(str(row["organization_id"]))
                document_id = UUID(str(row["document_id"]))
                job_id = UUID(str(row["job_id"]))
                lease_token = UUID(str(row["lease_token"]))
                source_uri = row["source_uri"]
                title = row["title"]
                metadata = row["metadata"]
                attempts = row["attempts"]
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Supabase returned an incomplete ingestion job") from exc
            expected_prefix = f"{organization_id}/{document_id}/"
            if (
                job_id.int == 0
                or lease_token.int == 0
                or not isinstance(source_uri, str)
                or not source_uri.startswith(expected_prefix)
                or source_uri[len(expected_prefix):] in {"", ".", ".."}
                or "/" in source_uri[len(expected_prefix):]
                or "\\" in source_uri
                or "\x00" in source_uri
                or not isinstance(title, str)
                or not title.strip()
                or not isinstance(metadata, dict)
                or isinstance(attempts, bool)
                or not isinstance(attempts, int)
                or attempts < 1
            ):
                raise ValueError("Supabase returned an invalid ingestion job")
            jobs.append(
                KnowledgeIngestionJob(
                    job_id=job_id,
                    organization_id=organization_id,
                    document_id=document_id,
                    source_uri=source_uri,
                    title=title,
                    metadata=metadata,
                    lease_token=lease_token,
                    attempts=attempts,
                )
            )
        return jobs

    async def claim(
        self, *, worker_id: str, limit: int = 10, lease_seconds: int = 600
    ) -> list[KnowledgeIngestionJob]:
        if not worker_id.strip() or len(worker_id) > 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 1 <= limit <= 50:
            raise ValueError("Worker batch size must be between 1 and 50")
        if not 30 <= lease_seconds <= 1800:
            raise ValueError("Worker lease must be between 30 and 1800 seconds")
        payload = await self._client.rpc(
            "claim_knowledge_ingestion_jobs",
            {
                "p_worker_id": worker_id,
                "p_limit": limit,
                "p_lease_seconds": lease_seconds,
            },
        )
        jobs = self._parse_jobs(payload)
        if len(jobs) > limit:
            raise ValueError("Supabase returned more ingestion jobs than requested")
        return jobs

    async def heartbeat(
        self, *, job_id: UUID, lease_token: UUID, lease_seconds: int = 600
    ) -> bool:
        if not 30 <= lease_seconds <= 1800:
            raise ValueError("Worker lease must be between 30 and 1800 seconds")
        result = await self._client.rpc(
            "heartbeat_knowledge_ingestion_job",
            {
                "p_job_id": str(job_id),
                "p_lease_token": str(lease_token),
                "p_lease_seconds": lease_seconds,
            },
        )
        return result is True

    async def fail(
        self,
        *,
        job_id: UUID,
        lease_token: UUID,
        error_code: str,
        retryable: bool,
    ) -> bool:
        safe_code = error_code if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", error_code) else "ingestion_error"
        result = await self._client.rpc(
            "fail_knowledge_ingestion_job",
            {
                "p_job_id": str(job_id),
                "p_lease_token": str(lease_token),
                "p_error_code": safe_code,
                "p_retryable": retryable,
            },
        )
        return result is True
