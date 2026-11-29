from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "supabase/migrations/20261126266000_dang_knowledge_ingestion_queue.sql"
WORKER = ROOT / "supabase/migrations/20261126268000_dang_knowledge_worker_completion.sql"
COMPLETION = ROOT / "supabase/migrations/20261128125959_dang_knowledge_ingestion_completion.sql"
BOOTSTRAP = ROOT / "supabase/tests/knowledge_ingestion_bootstrap.sql"
CI = ROOT / ".github/workflows/ci.yml"


def _function(sql: str, signature: str) -> str:
    start = sql.lower().index(signature.lower())
    marker = "as $function$"
    if marker in sql[start:].lower():
        body_start = sql.lower().index(marker, start)
        end = sql.index("$function$;", body_start) + len("$function$;")
    else:
        body_start = sql.lower().index("as $", start)
        end = sql.index("$;", body_start) + 3
    return sql[start:end].lower()


def test_additive_migration_preserves_the_original_queue_table_contract():
    sql = COMPLETION.read_text(encoding="utf-8").lower()
    original_queue = QUEUE.read_text(encoding="utf-8").lower()
    worker_migration = WORKER.read_text(encoding="utf-8").lower()
    assert "max_attempts integer not null default 5" in original_queue
    assert "claimed_by text" in original_queue
    assert "claimed_by = null" in worker_migration
    table = sql.split(
        "create table if not exists public.knowledge_ingestion_jobs (", 1
    )[1].split("\n);", 1)[0]

    assert "max_attempts integer not null default 5" in table
    assert "claimed_by text" in table
    assert "worker_id text" not in table
    assert "unique (document_id)" not in table
    assert "drop constraint if exists knowledge_ingestion_jobs_document_id_key" in sql
    assert "create unique index if not exists knowledge_ingestion_jobs_one_active_per_document" in sql
    assert "status = 'processing' and lease_token is not null" in table


def test_later_claim_and_failure_rpcs_keep_bounded_attempts_and_fencing():
    sql = COMPLETION.read_text(encoding="utf-8")
    claim = _function(sql, "create or replace function public.claim_knowledge_ingestion_jobs(")
    fail = _function(sql, "create or replace function public.fail_knowledge_ingestion_job(")

    assert "claimed_by = p_worker_id" in claim
    assert "job.max_attempts" in claim
    assert "for update of job skip locked" in claim
    assert "clock_timestamp()" in claim
    assert "worker_id =" not in claim

    assert "job.max_attempts" in fail
    assert "job.lease_token = p_lease_token" in fail
    assert "job.lease_expires_at > pg_catalog.clock_timestamp()" in fail
    assert "clock_timestamp()" in fail
    assert "worker_id =" not in fail


def test_later_heartbeat_and_chunk_commit_keep_service_role_and_lease_fencing():
    sql = COMPLETION.read_text(encoding="utf-8")
    heartbeat = _function(sql, "create or replace function public.heartbeat_knowledge_ingestion_job(")
    replace_chunks = _function(
        sql,
        "create or replace function public.replace_knowledge_document_chunks_from_worker(",
    )

    assert "auth.role() <> 'service_role'" in heartbeat
    assert "lease_token = p_lease_token" in heartbeat
    assert "lease_expires_at > pg_catalog.clock_timestamp()" in heartbeat
    assert "clock_timestamp()" in heartbeat

    assert "auth.role() <> 'service_role'" in replace_chunks
    assert "for update" in replace_chunks
    assert "lease_token = p_lease_token" in replace_chunks
    assert "lease_expires_at > pg_catalog.clock_timestamp()" in replace_chunks
    assert "vector_dims(v_embedding)" in replace_chunks
    assert "delete from public.knowledge_chunks" in replace_chunks
    assert "update public.knowledge_documents" in replace_chunks
    assert "set status = 'ready'" in replace_chunks
    assert "set status = 'completed'" in replace_chunks


def test_isolated_ci_replays_the_queue_chain_and_runs_its_sql_contract_test():
    ci = CI.read_text(encoding="utf-8")
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8")

    ordered = [
        "supabase/tests/knowledge_ingestion_bootstrap.sql",
        "supabase/migrations/20261126266000_dang_knowledge_ingestion_queue.sql",
        "supabase/migrations/20261126268000_dang_knowledge_worker_completion.sql",
        "supabase/migrations/20261128125959_dang_knowledge_ingestion_completion.sql",
        "supabase/tests/knowledge_ingestion_queue.sql",
    ]
    positions = [ci.index(path) for path in ordered]
    assert positions == sorted(positions)
    assert "create table auth.users" in bootstrap.lower()
    assert "create function auth.role()" in bootstrap.lower()



def test_vector_dimension_contract_is_aligned_across_runtime_provider_and_rpc():
    root = ROOT
    provider = (root / "apps/api/src/dang/knowledge/google.py").read_text(encoding="utf-8")
    runtime = (root / "apps/api/src/dang/knowledge/runtime_factory.py").read_text(encoding="utf-8")
    retrieval = (root / "apps/api/src/dang/knowledge/retrieval.py").read_text(encoding="utf-8")
    persistence = (root / "supabase/migrations/20261126260000_dang_knowledge_persistence_and_retrieval.sql").read_text(encoding="utf-8")
    rpc_contract = (root / "supabase/migrations/20261126265000_dang_knowledge_rpc_contracts.sql").read_text(encoding="utf-8")
    bootstrap = (root / "supabase/tests/knowledge_ingestion_bootstrap.sql").read_text(encoding="utf-8")

    assert "dimensions: int = 1024" in provider
    assert '"output_dimensionality": self._dimensions' in provider
    assert "KNOWLEDGE_EMBEDDING_DIMENSIONS = 1024" in runtime
    assert "requires exactly 1024 embedding dimensions" in runtime
    assert "embedding_dimensions: int = 1024" in retrieval
    assert "p_query_embedding extensions.vector(1024)" in persistence
    assert "chunk.embedding <=> p_query_embedding" in rpc_contract
    assert "vector_dims(chunk.embedding) = extensions.vector_dims(p_query_embedding)" in rpc_contract
    assert "embedding extensions.vector(1024)" in bootstrap


def test_hnsw_definition_is_only_treated_as_disposable_fixture_evidence():
    fixture = (ROOT / "tests/sql/bootstrap_knowledge_schema.sql").read_text(encoding="utf-8")
    candidate = (ROOT / "supabase/baseline/generated-candidate-2026-11-28.sql").read_text(encoding="utf-8")
    assert "using hnsw (embedding extensions.vector_cosine_ops)" in fixture.lower()
    assert "vector(4)" in fixture.lower()
    assert "using hnsw (embedding vector_cosine_ops)" in candidate.lower()
    assert "embedding\\" vector(1024)" in candidate.lower()
