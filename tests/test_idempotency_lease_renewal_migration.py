from pathlib import Path
import re


def test_idempotency_lease_renewal_is_bounded_and_fenced():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129110000_dang_idempotency_lease_renewal.sql"
    ).read_text()
    match = re.search(
        r"create\\s+or\\s+replace\\s+function\\s+public\\.renew_execution_idempotency_lease"
        r".*?\\bas\\s+\\$\\$(.*?)\\$\\$;",
        migration,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None
    body = re.sub(r"\\s+", " ", match.group(1).lower())
    for predicate in (
        "p_lease_seconds < 15",
        "p_lease_seconds > 300",
        "organization_id = p_organization_id",
        "idempotency_key = p_idempotency_key",
        "payload_fingerprint = p_payload_fingerprint",
        "lease_token = p_lease_token",
        "status = 'reserved'",
        "lease_expires_at > now()",
    ):
        assert predicate in body


def test_idempotency_lease_renewal_is_service_role_only():
    root = Path(__file__).resolve().parents[1]
    migration = (
        root
        / "supabase/migrations/20261129110000_dang_idempotency_lease_renewal.sql"
    ).read_text().lower()
    assert "revoke all on function public.renew_execution_idempotency_lease" in migration
    assert "from public, anon, authenticated" in migration
    assert "to service_role" in migration
