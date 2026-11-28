import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "deploy" / "cloudflare" / "test-gateway" / "worker.js"
N8N_BATCH = ROOT / "deploy" / "n8n" / "workflows" / "core-workflows-batch-3a-2026-11-28.json"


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


def test_n8n_receiver_snapshot_fails_closed_without_consistent_gateway_proof():
    workflows = json.loads(N8N_BATCH.read_text(encoding="utf-8"))
    central = next(item for item in workflows if item["id"] == "M7cQ53bNKkUCEHto")
    assert central["active"] is False
    node = next(item for item in central["nodes"] if item["name"] == "DANG Normalize API Envelope")
    code = node["parameters"]["jsCode"]
    assert "proofEnvelopeConsistent" in code
    assert "proof.expiresAt>now" in code
    assert "proof.userId===security.userId" in code
    assert "proof.tenantId===security.tenantId" in code
    assert "gatewayProofEnvelopeConsistent:proofEnvelopeConsistent" in code
    assert "cryptographic HMAC verification and replay storage remain separate release gates" in code


def test_cloudflare_local_secrets_are_ignored_but_template_is_tracked():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".dev.vars" in ignore
    assert ".dev.vars.*" in ignore
    assert "!.dev.vars.example" in ignore


def test_cloudflare_supabase_bindings_are_documented_in_local_template():
    template = (ROOT / "deploy" / "cloudflare" / "test-gateway" / ".dev.vars.example").read_text(encoding="utf-8")
    assert "DANG_SUPABASE_URL=" in template
    assert "DANG_SUPABASE_PUBLISHABLE_KEY=" in template
    assert "DANG_GATEWAY_HMAC_KEY=" in template
    assert "DANG_N8N_WEBHOOK_KEY=" in template


def test_n8n_receiver_routes_unverified_gateway_to_blocked_response():
    workflows = json.loads(N8N_BATCH.read_text(encoding="utf-8"))
    central = next(item for item in workflows if item["id"] == "M7cQ53bNKkUCEHto")
    assert central["active"] is False
    connections = central["connections"]
    assert connections["DANG Normalize API Envelope"]["main"][0][0]["node"] == "DANG Gateway Verified?"
    branches = connections["DANG Gateway Verified?"]["main"]
    assert branches[0][0]["node"] == "DANG Execute WF-040 Orchestrator"
    assert branches[1][0]["node"] == "DANG Reject Unverified Gateway"
    reject = next(item for item in central["nodes"] if item["name"] == "DANG Reject Unverified Gateway")
    code = reject["parameters"]["jsCode"]
    assert "GATEWAY_NOT_VERIFIED" in code
    assert "businessOperationExecuted:false" in code
