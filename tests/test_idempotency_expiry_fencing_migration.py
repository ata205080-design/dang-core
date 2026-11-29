from pathlib import Path
import re


def test_terminal_idempotency_write_requires_live_lease_and_current_fence():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129100000_dang_idempotency_expiry_fencing.sql"
    ).read_text()
    match = re.search(
        r"create\s+or\s+replace\s+function\s+public\.complete_execution_idempotency"
        r".*?\bas\s+\$\$(.*?)\$\$;",
        migration,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None
    body = re.sub(r"\s+", " ", match.group(1).lower())
    assert "lease_token = p_lease_token" in body
    assert "lease_expires_at > now()" in body
    assert "payload_fingerprint = p_payload_fingerprint" in body
    assert "status = 'reserved'" in body


def test_expiry_fencing_migration_does_not_grant_client_execution():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129100000_dang_idempotency_expiry_fencing.sql"
    ).read_text().lower()
    assert "grant execute" not in migration
    assert "from public, anon, authenticated" not in migration
