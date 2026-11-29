from pathlib import Path
import re


def test_accepted_execution_is_persisted_and_never_reclaimed_as_a_new_dispatch():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129130000_dang_accepted_execution_idempotency.sql"
    ).read_text()
    assert "'accepted'" in migration
    assert "status = 'accepted'" in migration
    assert "'outcome', 'in_progress', 'response', v_row.response" in migration
    assert "lease_expires_at <= now()" in migration

    match = re.search(
        r"create\s+or\s+replace\s+function\s+public\.mark_execution_idempotency_accepted"
        r".*?\bas\s+\$\$(.*?)\$\$;",
        migration,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None
    body = re.sub(r"\s+", " ", match.group(1).lower())
    for predicate in (
        "p_response->>'status' <> 'accepted'",
        "lease_token = p_lease_token",
        "status = 'reserved'",
        "lease_expires_at > now()",
    ):
        assert predicate in body


def test_accepted_state_is_nonterminal_but_has_a_persisted_response():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129130000_dang_accepted_execution_idempotency.sql"
    ).read_text().lower()
    assert "status in ('accepted', 'succeeded', 'failed')" in migration
    assert "where status = 'accepted'" in migration



def test_phase48_migration_has_a_fail_closed_canonical_schema_preflight():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129130000_dang_accepted_execution_idempotency.sql"
    ).read_text().lower()
    assert "to_regclass('public.execution_idempotency') is null" in migration
    assert "expected response consistency constraint is absent" in migration
    assert "execution_idempotency_response_consistency" in migration
    assert "recover and verify its canonical source migration first" in migration
