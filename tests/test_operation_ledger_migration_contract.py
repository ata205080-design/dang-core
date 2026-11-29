from pathlib import Path
import re


MIGRATION = (
    Path(__file__).parents[1]
    / "supabase"
    / "migrations"
    / "20261129100000_dang_operation_ledger_transactional_outbox.sql"
)


def _function_body(sql: str, function_name: str) -> str:
    marker = f"create or replace function public.{function_name}("
    start = sql.lower().find(marker.lower())
    assert start >= 0, f"Missing function: {function_name}"
    body_start = sql.find("as $$", start)
    assert body_start >= 0, f"Missing function body: {function_name}"
    body_start += len("as $$")
    body_end = sql.find("$$;", body_start)
    assert body_end >= 0, f"Unterminated function body: {function_name}"
    return sql[body_start:body_end]


def test_operation_lease_boundaries_use_wall_clock_time():
    sql = MIGRATION.read_text(encoding="utf-8")
    lease_functions = (
        "claim_agent_outbox",
        "complete_agent_outbox",
        "fail_agent_outbox",
        "claim_agent_operation",
        "renew_agent_operation_lease",
        "reconcile_expired_agent_operations",
        "complete_agent_operation",
    )

    for function_name in lease_functions:
        body = _function_body(sql, function_name)
        assert "clock_timestamp()" in body, function_name
        assert re.search(r"\\bnow\\s*\\(", body, flags=re.IGNORECASE) is None, function_name
