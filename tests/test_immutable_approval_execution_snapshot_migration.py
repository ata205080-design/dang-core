from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = (
    ROOT
    / "supabase"
    / "migrations"
    / "20261129150000_dang_immutable_approval_execution_snapshot.sql"
)


def test_duplicate_pending_approval_cannot_replace_execution_snapshot():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "create or replace function public.create_approval_request(" in sql
    assert "on conflict (approval_id) do nothing" in sql
    assert "for update" in sql
    assert "v_existing_snapshot is distinct from p_execution_snapshot" in sql
    assert "approval execution snapshot is immutable" in sql


def test_approval_snapshot_idempotency_key_matches_runtime_contract():
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "^[A-Za-z0-9:_-]{16,128}$" in sql
    assert "p_execution_snapshot->>'tool_id' is distinct from p_tool_key" in sql
    assert "p_execution_snapshot->>'tool_version' is distinct from p_tool_version" in sql
    assert "jsonb_typeof(p_execution_snapshot->'arguments')" in sql


def test_approval_snapshot_rpc_remains_service_role_only():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "revoke all on function public.create_approval_request(" in sql
    assert "from public, anon, authenticated" in sql
    assert "to service_role" in sql
