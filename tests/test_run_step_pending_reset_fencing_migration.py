from pathlib import Path
import re


def test_run_step_trigger_requires_live_lease_for_mutating_non_pending_steps():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129120000_dang_run_step_pending_reset_fencing.sql"
    ).read_text()
    match = re.search(
        r"create\\s+or\\s+replace\\s+function\\s+private\\.enforce_agent_run_step_lease"
        r".*?\\bas\\s+\\$\\$(.*?)\\$\\$;",
        migration,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None
    body = re.sub(r"\\s+", " ", match.group(1).lower())
    assert "new.status <> 'pending'" in body
    assert "tg_op = 'update' and old.status <> 'pending'" in body
    assert "new.lease_token is null" in body
    assert "l.lease_token = new.lease_token" in body
    assert "l.expires_at > now()" in body


def test_run_step_fencing_patch_does_not_change_table_or_trigger_identity():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129120000_dang_run_step_pending_reset_fencing.sql"
    ).read_text().lower()
    assert "create table" not in migration
    assert "create trigger" not in migration
    assert "create or replace function private.enforce_agent_run_step_lease" in migration
