import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "deploy" / "cloudflare" / "test-gateway" / "worker.js"


def test_agent_gateway_uses_supabase_auth_user_endpoint():
    source = WORKER.read_text(encoding="utf-8")
    assert 'base+"/auth/v1/user"' in source
    agent_route = source.split('if(url.pathname==="/v1/agent/execute"){', 1)[1].split("const match=url.pathname.match", 1)[0]
    assert "verifySupabaseMembership(env,auth.slice(7),tenantId)" in agent_route
    assert "verifyJwt(" not in agent_route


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


def test_agent_gateway_bounds_chunked_request_bodies():
    source = WORKER.read_text(encoding="utf-8")
    assert "async function readJsonLimited(request,maxBytes)" in source
    assert "total>maxBytes" in source
    assert "readJsonLimited(request,24000)" in source


def test_gateway_hmac_uses_explicit_canonical_context_fields():
    source = WORKER.read_text(encoding="utf-8")
    assert 'identity.issuer,identity.userId,tenantId,identity.role' in source
    assert 'String(issuedAt),String(expiresAt),jti].join("|")' in source
    assert '"X-DANG-Gateway-Signature":gatewayProof.signature' in source


def test_worker_javascript_module_syntax():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed in this test environment")
    result = subprocess.run(
        [node, "--input-type=module", "--check"],
        input=WORKER.read_text(encoding="utf-8"),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
