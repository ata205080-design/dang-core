from __future__ import annotations

from dataclasses import dataclass

from dang.knowledge.ingestion import KnowledgeIngestionPipeline
from dang.knowledge.queue import SupabaseKnowledgeIngestionQueue
from dang.knowledge.retrieval import HybridKnowledgeSearch
from dang.knowledge.supabase_repository import SupabaseKnowledgeRepository
from dang.knowledge.worker import KnowledgeIngestionWorker


@dataclass(frozen=True)
class KnowledgeRuntime:
    repository: SupabaseKnowledgeRepository
    ingestion: KnowledgeIngestionPipeline
    search: HybridKnowledgeSearch
    queue: SupabaseKnowledgeIngestionQueue | None = None
    worker: KnowledgeIngestionWorker | None = None
    max_upload_bytes: int = 10 * 1024 * 1024

    def __post_init__(self) -> None:
        if not 1 <= self.max_upload_bytes <= 100 * 1024 * 1024:
            raise ValueError("Knowledge upload limit must be between 1 byte and 100 MiB")
