from pathlib import Path


MIGRATION = Path(
    "supabase/migrations/20261129160000_dang_run_lease_clock_and_row_fencing.sql"
)


def test_run_lease_expiry_uses_wall_clock_after_lock_contention():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "clock_timestamp()" in sql
    assert "expires_at <= clock_timestamp()" in sql
    assert "expires_at > clock_timestamp()" in sql
    assert "expires_at <= now()" not in sql
    assert "expires_at > now()" not in sql


def test_step_transition_locks_the_exact_tenant_run_lease_before_accepting_token():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    trigger_body = sql.split(
        "create or replace function private.enforce_agent_run_step_lease()",
        maxsplit=1,
    )[1].split("$$;", maxsplit=1)[0]

    assert "l.organization_id = new.organization_id" in trigger_body
    assert "l.run_id = new.run_id" in trigger_body
    assert "l.lease_token = new.lease_token" in trigger_body
    assert "select l.expires_at" in trigger_body
    assert "for update" in trigger_body
    assert "if not found or v_expires_at <= clock_timestamp()" in trigger_body


def test_recovery_candidate_discovery_uses_the_same_wall_clock_expiry():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "create or replace function public.list_recoverable_agent_runs" in sql
    assert "l.expires_at <= clock_timestamp()" in sql
    assert "list_recoverable_agent_runs(integer)" in sql


def test_run_lease_rpc_signatures_and_service_role_boundary_are_preserved():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "claim_agent_run(uuid, uuid, text, integer)" in sql
    assert "renew_agent_run_lease(uuid, uuid, text, uuid, integer)" in sql
    assert "release_agent_run_lease(uuid, uuid, text, uuid)" in sql
    assert "revoke all on function public.claim_agent_run" in sql
    assert "revoke all on function public.renew_agent_run_lease" in sql
    assert "revoke all on function public.release_agent_run_lease" in sql
    assert "to service_role" in sql


def test_recovery_discovery_function_uses_a_complete_dollar_quoted_body():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "language plpgsql\\nsecurity definer\\nset search_path = ''\\nas $$\\nbegin" in sql
    assert "limit p_limit;\\nend;\\n$$;" in sql
    assert "as $\\nbegin" not in sql
    assert "\\n$;\\n" not in sql
