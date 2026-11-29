from pathlib import Path
import re


def _migration_text() -> str:
    root = Path(__file__).resolve().parents[1]
    return (
        root
        / "supabase/migrations/20261129140000_dang_run_step_lease_handoff.sql"
    ).read_text()


def test_new_lease_owner_can_replace_previous_step_token():
    migration = _migration_text()
    match = re.search(
        r"create\s+or\s+replace\s+function\s+public\.record_agent_run_step"
        r".*?\bas\s+\$\$(.*?)\$\$;",
        migration,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None
    body = re.sub(r"\s+", " ", match.group(1).lower())
    assert "lease_token = coalesce(excluded.lease_token, agent_run_steps.lease_token)" in body
    assert "where agent_run_steps.status <> 'succeeded'" in body
    assert "agent_run_steps.lease_token is null" not in body
    assert "agent_run_steps.lease_token = excluded.lease_token" not in body


def test_database_trigger_remains_authoritative_for_live_lease_validation():
    migration = _migration_text().lower()
    assert "agent_run_steps_require_active_lease" in migration
    assert "to_regclass('public.agent_run_steps')" in migration
    assert "to_regclass('public.agent_run_leases')" in migration
    assert "to_regprocedure(" in migration
    assert "lease handoff prerequisites are missing" in migration


def test_handoff_migration_preserves_service_role_only_rpc_boundary():
    migration = _migration_text().lower()
    signature = (
        "public.record_agent_run_step("
        "uuid, uuid, integer, text, text, text, text, jsonb, jsonb, "
        "text, text, uuid, text)"
    )
    assert f"revoke all on function {signature}" in migration
    assert f"grant execute on function {signature} to service_role" in migration
    assert "from public, anon, authenticated" in migration


def test_handoff_does_not_remove_succeeded_step_immutability():
    migration = _migration_text().lower()
    assert "where agent_run_steps.status <> 'succeeded'" in migration
    assert "create trigger" not in migration
    assert "drop trigger" not in migration
