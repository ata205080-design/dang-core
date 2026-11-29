from pathlib import Path
import re


MIGRATION = Path(
    "supabase/migrations/20261129170000_dang_idempotency_wall_clock_fencing.sql"
)


def _function_body(sql: str, function_name: str) -> str:
    match = re.search(
        rf"create\\s+or\\s+replace\\s+function\\s+public\\.{function_name}"
        rf".*?\\bas\\s+\\$\\$(.*?)\\$\\$;",
        sql,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None, f"missing function: {function_name}"
    return re.sub(r"\\s+", " ", match.group(1).lower())


def test_all_idempotency_lease_decisions_use_wall_clock_not_transaction_time():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "now()" not in sql
    assert "clock_timestamp()" in sql
    for function_name in (
        "reserve_execution_idempotency",
        "renew_execution_idempotency_lease",
        "mark_execution_idempotency_accepted",
        "complete_execution_idempotency",
    ):
        body = _function_body(sql, function_name)
        assert "clock_timestamp()" in body


def test_reservation_locks_before_expiry_decision_and_never_reclaims_expired_key():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    body = _function_body(sql, "reserve_execution_idempotency")

    assert "for update" in body
    assert "lease_expires_at <= clock_timestamp()" in body
    assert "set status = 'accepted'" in body
    assert "'idempotency_lease_expired_uncertain'" in body
    assert "'outcome', 'in_progress'" in body
    assert "'outcome', 'acquired'" not in body.split(
        "if v_row.lease_expires_at <= clock_timestamp() then", maxsplit=1
    )[1]


def test_renewal_acceptance_and_terminal_completion_are_live_lease_fenced():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    for function_name in (
        "renew_execution_idempotency_lease",
        "mark_execution_idempotency_accepted",
        "complete_execution_idempotency",
    ):
        body = _function_body(sql, function_name)
        assert "organization_id = p_organization_id" in body
        assert "idempotency_key = p_idempotency_key" in body
        assert "payload_fingerprint = p_payload_fingerprint" in body
        assert "lease_token = p_lease_token" in body
        assert "status = 'reserved'" in body
        assert "lease_expires_at > clock_timestamp()" in body


def test_idempotency_rpc_signatures_and_service_role_only_grants_are_preserved():
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    signatures = (
        "reserve_execution_idempotency(uuid, text, text, text)",
        "renew_execution_idempotency_lease(uuid, text, text, uuid, integer)",
        "mark_execution_idempotency_accepted(uuid, text, text, uuid, jsonb)",
        "complete_execution_idempotency(uuid, text, text, uuid, text, jsonb)",
    )
    for signature in signatures:
        assert signature in sql

    assert sql.count("from public, anon, authenticated") == 4
    assert sql.count("to service_role") == 4
    assert "to_regclass('public.execution_idempotency') is null" in sql
