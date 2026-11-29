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



def test_expired_reserved_lease_is_quarantined_instead_of_reclaimed():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129130000_dang_accepted_execution_idempotency.sql"
    ).read_text().lower()
    match = re.search(
        r"if v_row\.lease_expires_at <= now\(\) then(.*?)end if;",
        migration,
        flags=re.DOTALL,
    )
    assert match is not None
    expired_branch = re.sub(r"\s+", " ", match.group(1))
    assert "set status = 'accepted'" in expired_branch
    assert "idempotency_lease_expired_uncertain" in expired_branch
    assert "'outcome', 'in_progress'" in expired_branch
    assert "lease_token = gen_random_uuid()" not in expired_branch
    assert "'outcome', 'acquired'" not in expired_branch



def test_accepted_status_is_added_to_the_existing_status_check_constraint():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129130000_dang_accepted_execution_idempotency.sql"
    ).read_text().lower()
    assert "execution_idempotency_status_check" in migration
    assert "drop constraint execution_idempotency_status_check" in migration
    assert "check (status in ('reserved', 'accepted', 'succeeded', 'failed'))" in migration
    assert "expected idempotency status constraint is absent" in migration
