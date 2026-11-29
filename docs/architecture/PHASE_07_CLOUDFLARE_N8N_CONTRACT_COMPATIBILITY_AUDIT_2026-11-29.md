# Phase 07 — Cloudflare / n8n Contract-Level Compatibility Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only comparison of the deployed test Worker source, checked-in n8n workflow snapshots, and the FastAPI Agent Core dispatcher/adapter. This phase records exact envelope mismatches. No workflow, Worker, API runtime, secret, database, or deployment was changed.

## 1. Cloudflare Worker envelope
The test Worker POST /v1/agent/execute:
- authenticates the Supabase bearer token and active organization membership;
- reads the caller idempotency key from the HTTP Idempotency-Key header;
- normalizes request, operation, requestedWorkflowIds, requiresKnowledge, requestedTools and payload;
- signs a proof over that normalized request envelope;
- forwards requestId, securityContext, gatewayProof, gatewayStatus and traceId to n8n.

The forwarded securityContext contains verified=true, tenantId, userId, roles and departmentId. The Worker does not include securityContext.source. It also does not emit a top-level idempotencyKey; the caller's idempotency key is in requestId and inside gatewayProof.idempotencyKey.

## 2. WF-010 snapshot contract mismatch
The checked-in WF-010 AI Request Gateway snapshot validates:
- securityContext.verified === true AND securityContext.source === "cloudflare-gateway";
- requestId between 8 and 128 characters;
- request text in request or payload;
- for mutating operations, a top-level input.idempotencyKey between 8 and 128 characters.

It then normalizes the request and carries idempotencyKey forward.

Direct comparison yields:
1. Worker omits securityContext.source, so WF-010 trustedGatewayContext check fails for the Worker-generated envelope.
2. Worker places the idempotency key in requestId and gatewayProof, while WF-010 reads input.idempotencyKey. Mutating requests can fail WF-010 idempotency validation.
3. Worker emits gatewayProof and gatewayStatus, but the WF-010 snapshot's own validation does not verify the proof. A separate preceding Cloudflare proof-verification step is therefore essential; the WF-010 sticky note explicitly says JWT/HMAC verification is performed by Cloudflare and the workflow is internal-only.
4. The Worker signs requestedWorkflowIds, while the WF-010 normalizer accepts request.requestedTools and other request fields. The top-level Worker requestEnvelope contains requestedWorkflowIds, requestedTools, requiresKnowledge and payload; WF-010 reads request.request or request.payload, then normalizes only selected fields. Requested workflow IDs are not retained in WF-010 normalized request.

This means the checked-in WF-010 snapshot is not contract-compatible with the current Worker envelope without a deliberate normalization/mapping step. It does not prove that the live central workflow has the same exact snapshot or that its separate verifier is missing; the live workflow draft must be compared node-by-node before any edit.

## 3. FastAPI Agent Core direct n8n contract mismatch
The FastAPI ToolDispatcher sends a distinct payload:
- contract_version, request_id, trace_id, organization_id;
- actor { user_id, role };
- tool { tool_id, version, workflow_id };
- input (tool arguments);
- execution { idempotency_key, approval_id }.

N8nAdapter sends X-DANG-Gateway-Key as its authentication header. This payload does not contain Cloudflare's gatewayProof, gatewayStatus, securityContext, requestId, or request fields. It is not the same envelope as the Worker-to-n8n path.

The adapter's contract test only proves serialization and response parsing against an HTTP mock. It does not prove that the deployed Central Agent webhook accepts this direct API payload. The direct shared-key path must not be treated as equivalent to Supabase-authenticated Cloudflare identity.

## 4. Security interpretation
- The Worker path has a Supabase-authenticated user and signed, short-lived, replay-protected proof.
- The direct API path is a server-to-server shared-key request. It can be safe only if the API constructs TrustedExecutionContext from verified Supabase identity/RLS and the receiving n8n boundary explicitly authenticates this service caller and validates the actor/tenant envelope. The shared key alone does not establish an end-user identity.
- A top-level field named securityContext or verified must never be trusted merely because a caller supplied it. The receiving workflow must require successful cryptographic proof verification or a separately authenticated service-to-service identity.
- Do not add a literal source field to the Worker request and treat that alone as proof. Any source marker is descriptive only; cryptographic verification remains authoritative.

## 5. Safe reconciliation design (not implemented)
Recommended compatibility boundary:
1. Keep the Cloudflare Worker as the public/client ingress and source of end-user identity.
2. Keep the proof verifier before any n8n execution or side-effecting branch.
3. Introduce one explicit, versioned internal envelope after successful proof verification. It should carry authenticated tenant/user/role, request/trace IDs, idempotency key, operation intent, selected tool/workflow, bounded arguments and approval reference.
4. Map the Worker envelope to that internal envelope in one controlled n8n normalization node. Reject unknown fields and mismatched proof/body identity.
5. For the API direct server-to-server path, either route through the same authenticated Gateway contract or define a distinct service-authenticated contract with separate verifier and tests. Do not mix the two identity mechanisms.
6. Preserve tool-level actor/tenant fingerprinting, durable Supabase idempotency, approval snapshots, output-schema validation and execution persistence.
7. Add contract tests for read-only and mutating envelopes, missing source marker, missing idempotency key, mismatched proof/body tenant or user, replayed proof, unknown fields, oversized input and cross-path confusion.

No change should be made to WF-010 or the live Central Agent until its live node graph, current webhook payload and actual callers have been reconciled with this snapshot.

## 6. Phase 07 gate
| Item | Finding | Status |
|---|---|---|
| Worker Supabase identity | Verified in Worker source | Implemented; positive E2E unproven |
| Worker HMAC proof | Signed over normalized request envelope | Implemented; positive n8n E2E unproven |
| Worker → WF-010 source field | Worker omits source; WF-010 requires it | Contract mismatch |
| Worker → WF-010 idempotency | Worker uses requestId/proof; WF-010 reads idempotencyKey | Mutating-path mismatch |
| Proof verification ordering | Separate verifier required before WF-010 | Live graph must be rechecked |
| API Agent Core → n8n | Different envelope and shared-key auth | Separate trust contract unresolved |
| Existing dispatcher safeguards | Tenant/actor fingerprint, approval and durable persistence | Preserve |
| Production readiness | No positive authenticated E2E | Blocked |

## Outcome
Phase 07 identifies a concrete Worker-to-WF-010 envelope mismatch and a separate API-to-n8n trust contract. The correct next step is a minimal, test-first contract mapping after live Central Agent graph comparison—not replacing n8n, Cloudflare, Supabase, Agent Core, or the execution ledger. No runtime or production resource was changed.
