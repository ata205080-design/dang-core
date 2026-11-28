from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "deploy" / "cloudflare" / "test-gateway" / "worker.js"


def test_agent_gateway_uses_supabase_auth_user_endpoint():
    source = WORKER.read_text(encoding="utf-8")
    assert 'base+"/auth/v1/user"' in source
    assert "verifySupabaseMembership(env,auth.slice(7),tenantId)" in source
    assert "claims=await verifyJwt(auth.slice(7))" not in source


def test_agent_gateway_uses_rls_membership_lookup_scoped_to_user_and_tenant():
    source = WORKER.read_text(encoding="utf-8")
    assert '"/rest/v1/organization_members"' in source
    assert 'membershipUrl.searchParams.set("organization_id","eq."+tenantId)' in source
    assert 'membershipUrl.searchParams.set("user_id","eq."+user.id)' in source
    assert 'membershipUrl.searchParams.set("limit","2")' in source
    assert "memberships.length!==1" in source
    assert 'membership.status!=="active"' in source


def test_agent_gateway_propagates_only_database_membership_role_and_department():
    source = WORKER.read_text(encoding="utf-8")
    assert "roles:[identity.role]" in source
    assert "departmentId:identity.departmentId" in source
    assert "gatewayProof," in source
    assert '"X-DANG-Gateway-Signature":gatewayProof.signature' in source


def test_gateway_never_requires_supabase_service_role_key():
    source = WORKER.read_text(encoding="utf-8")
    assert "SUPABASE_SERVICE_ROLE_KEY" not in source
    assert "service_role" not in source
