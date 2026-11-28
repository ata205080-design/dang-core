import json
import shutil
import subprocess
import tomllib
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


def test_n8n_receiver_keeps_identity_untrusted_until_worker_verification():
    workflows = json.loads(N8N_BATCH.read_text(encoding="utf-8"))
    central = next(item for item in workflows if item["id"] == "M7cQ53bNKkUCEHto")
    assert central["active"] is False
    assert len(central["nodes"]) == 9

    normalize = next(item for item in central["nodes"] if item["name"] == "DANG Normalize API Envelope")
    normalize_code = normalize["parameters"]["jsCode"]
    assert "verified:false" in normalize_code
    assert "PENDING_VERIFICATION" in normalize_code
    assert "gatewayProof:proof" in normalize_code
    assert "envelopeValidation" in normalize_code

    verifier = next(item for item in central["nodes"] if item["name"] == "DANG Cloudflare Proof Verification")
    assert verifier["type"] == "n8n-nodes-base.httpRequest"
    assert verifier["parameters"]["url"].endswith("/v1/gateway/verify")
    assert verifier["parameters"]["authentication"] == "genericCredentialType"
    assert verifier["parameters"]["genericAuthType"] == "httpHeaderAuth"
    assert verifier["credentials"]["httpHeaderAuth"]["id"] == "C5EYoCkLZMfhqbqD"
    body_expression = verifier["parameters"]["jsonBody"]
    for field in ("gatewayCandidate", "securityContext", "gatewayStatus"):
        assert field in body_expression

    apply_identity = next(item for item in central["nodes"] if item["name"] == "DANG Verify Authenticated Gateway Envelope")
    apply_code = apply_identity["parameters"]["jsCode"]
    assert "response.verified===true" in apply_code
    assert "identityMatches" in apply_code
    assert "response.jti===proof.jti" in apply_code
    assert "verified:false" in apply_code

    connections = central["connections"]
    assert connections["DANG Normalize API Envelope"]["main"][0][0]["node"] == "DANG Envelope Valid?"
    assert connections["DANG Envelope Valid?"]["main"][0][0]["node"] == "DANG Cloudflare Proof Verification"
    assert connections["DANG Cloudflare Proof Verification"]["main"][0][0]["node"] == "DANG Verify Authenticated Gateway Envelope"
    assert connections["DANG Verify Authenticated Gateway Envelope"]["main"][0][0]["node"] == "DANG Gateway Verified?"
    branches = connections["DANG Gateway Verified?"]["main"]
    assert branches[0][0]["node"] == "DANG Execute WF-040 Orchestrator"
    assert branches[1][0]["node"] == "DANG Reject Unverified Gateway"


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
    assert connections["DANG Verify Authenticated Gateway Envelope"]["main"][0][0]["node"] == "DANG Gateway Verified?"
    branches = connections["DANG Gateway Verified?"]["main"]
    assert branches[0][0]["node"] == "DANG Execute WF-040 Orchestrator"
    assert branches[1][0]["node"] == "DANG Reject Unverified Gateway"
    reject = next(item for item in central["nodes"] if item["name"] == "DANG Reject Unverified Gateway")
    code = reject["parameters"]["jsCode"]
    assert "BLOCKED" in code
    assert "businessOperationExecuted:false" in code
    assert "INVALID_ENVELOPE" in code
    assert "GATEWAY_VERIFICATION_UNAVAILABLE" in code


def test_worker_and_live_n8n_share_the_gateway_header_credential():
    source = WORKER.read_text(encoding="utf-8")
    assert '"X-DANG-Gateway-Key":env.DANG_N8N_WEBHOOK_KEY' in source
    assert 'request.headers.get("x-dang-gateway-key")' in source

    workflows = json.loads(N8N_BATCH.read_text(encoding="utf-8"))
    central = next(item for item in workflows if item["id"] == "M7cQ53bNKkUCEHto")
    trigger = next(item for item in central["nodes"] if item["name"] == "DANG Agent API Trigger")
    verifier = next(item for item in central["nodes"] if item["name"] == "DANG Cloudflare Proof Verification")
    assert trigger["credentials"]["httpHeaderAuth"]["id"] == "C5EYoCkLZMfhqbqD"
    assert verifier["credentials"]["httpHeaderAuth"]["id"] == "C5EYoCkLZMfhqbqD"
    assert verifier["parameters"]["genericAuthType"] == "httpHeaderAuth"
    # Header Auth credential name/value are intentionally not stored in the workflow export.


def test_agent_gateway_uses_guarded_configurable_n8n_webhook_target():
    source = WORKER.read_text(encoding="utf-8")
    assert 'env.DANG_N8N_WEBHOOK_URL||"https://ata66.app.n8n.cloud/webhook-test/dang-agent-core"' in source
    assert 'webhookTarget.protocol!=="https:"' in source
    assert 'webhookTarget.hostname!=="ata66.app.n8n.cloud"' in source
    assert '"/webhook-test/dang-agent-core","/webhook/dang-agent-core"' in source
    assert "AbortSignal.timeout(10000)" in source
    example = (ROOT / "deploy" / "cloudflare" / "test-gateway" / ".dev.vars.example").read_text(encoding="utf-8")
    assert "DANG_N8N_WEBHOOK_URL=https://ata66.app.n8n.cloud/webhook-test/dang-agent-core" in example


def test_cloudflare_worker_local_runtime_imports_are_present():
    import re

    gateway = ROOT / "deploy" / "cloudflare" / "test-gateway"
    source_files = [gateway / "worker.js", *sorted((gateway / "src").glob("*.js"))]
    assert (gateway / "src" / "cf.js").is_file()
    assert (gateway / "src" / "index.js").is_file()
    assert len(source_files) >= 16
    missing = []
    for source_path in source_files:
        source = source_path.read_text(encoding="utf-8")
        for relative in re.findall(r'''(?:from\\s*|import\\s*)["'](\\./[^"']+)["']''', source):
            target = (source_path.parent / relative).resolve()
            if target.suffix == "":
                target = target.with_suffix(".js")
            if not target.is_file():
                missing.append(f"{source_path.relative_to(ROOT)} -> {relative}")
    assert not missing, "Missing Cloudflare runtime imports: " + ", ".join(missing)


def test_worker_cryptographically_verifies_gateway_hmac():
    source = WORKER.read_text(encoding="utf-8")
    assert 'if(url.pathname==="/v1/gateway/verify")' in source
    assert "readJsonLimited(request,32000)" in source
    assert 'constantTimeStringEqual(request.headers.get("x-dang-gateway-key"),env.DANG_N8N_WEBHOOK_KEY)' in source
    assert 'crypto.subtle.verify("HMAC"' in source
    assert 'proof.idempotencyKey===requestId' in source
    assert "proof.requestHash===requestHash" in source
    assert "hashRequestPayload(requestEnvelope)" in source
    assert "async function hashRequestPayload(value)" in source
    assert 'proof.tenantId===security.tenantId' in source
    assert 'security.verified===true&&body.gatewayStatus==="VERIFIED_GATEWAY"' in source
    assert 'proof.userId===security.userId' in source
    assert "roles.length===1&&roles[0]===proof.role" in source


def test_worker_replay_guard_uses_sqlite_durable_object_and_one_time_jti():
    source = WORKER.read_text(encoding="utf-8")
    config = (ROOT / "deploy" / "cloudflare" / "test-gateway" / "wrangler.toml").read_text(encoding="utf-8")
    assert "export class GatewayReplayGuard" in source
    assert 'import { DurableObject } from "cloudflare:workers";' in source
    assert "export class GatewayReplayGuard extends DurableObject" in source
    assert "transactionSync" in source
    assert "INSERT OR IGNORE INTO replay_proofs" in source
    assert 'DANG_REPLAY.idFromName(proof.tenantId+"|"+proof.userId)' in source
    assert 'idempotency_key TEXT PRIMARY KEY' in source
    assert 'jti TEXT NOT NULL UNIQUE' in source
    assert 'body.idempotencyKey' in source
    parsed_config = tomllib.loads(config)
    assert parsed_config["durable_objects"]["bindings"] == [
        {"name": "DANG_REPLAY", "class_name": "GatewayReplayGuard"}
    ]
    assert parsed_config["migrations"] == [
        {"tag": "v1", "new_sqlite_classes": ["GatewayReplayGuard"]}
    ]
    assert "exports" not in parsed_config


def test_worker_signature_verification_fails_closed_when_replay_guard_missing():
    source = WORKER.read_text(encoding="utf-8")
    assert 'if(!env.DANG_REPLAY)return {verified:false,code:"REPLAY_GUARD_UNAVAILABLE",status:503}' in source
    assert 'if(!validSignature)return {verified:false,code:"SIGNATURE_INVALID"}' in source
    assert 'code:"REPLAY_DETECTED"' in source


def test_gateway_hmac_signer_and_verifier_use_matching_canonical_claim_order():
    source = WORKER.read_text(encoding="utf-8")
    signer = source.split("async function signGatewayProof", 1)[1].split("export class GatewayReplayGuard", 1)[0]
    verifier = source.split("async function verifyGatewayProof", 1)[1].split("export default", 1)[0]
    signer_fields = ["keyId", "identity.issuer", "identity.userId", "tenantId", "identity.role", "identity.departmentId", "idempotencyKey", "requestHash", "issuedAt", "expiresAt", "jti"]
    verifier_fields = ["proof.keyId", "proof.issuer", "proof.userId", "proof.tenantId", "proof.role", "proof.departmentId", "proof.idempotencyKey", "proof.requestHash", "proof.issuedAt", "proof.expiresAt", "proof.jti"]
    for field in signer_fields:
        assert field in signer
    for field in verifier_fields:
        assert field in verifier
    assert 'join("|")' in signer
    assert 'join("|")' in verifier


def test_gateway_verifier_uses_constant_time_shared_secret_comparison():
    source = WORKER.read_text(encoding="utf-8")
    assert "function constantTimeStringEqual(a,b)" in source
    assert 'constantTimeStringEqual(request.headers.get("x-dang-gateway-key"),env.DANG_N8N_WEBHOOK_KEY)' in source
    assert 'parsed.pathname!=="/"' in source


def test_worker_hmac_verifier_runtime_rejects_tamper_and_replay():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed in this test environment")
    result = subprocess.run(
        [node, str(ROOT / "tests" / "test_cloudflare_hmac_runtime.mjs"), str(WORKER)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "HMAC + replay runtime checks passed" in result.stdout
