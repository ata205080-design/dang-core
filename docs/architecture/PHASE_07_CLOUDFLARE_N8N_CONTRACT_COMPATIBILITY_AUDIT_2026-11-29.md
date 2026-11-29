# Phase 07 — Live Cloudflare / n8n Contract Reconciliation
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only comparison of the deployed test Worker source, the live n8n draft workflows, checked-in workflow snapshots, and the FastAPI Agent Core dispatcher/adapter. This document supersedes the preliminary Phase 07 snapshot-only interpretation below. No workflow, Worker, API runtime, secret, database, or deployment was changed.

## 1. Live Central Agent path — verified by graph inspection
Live n8n workflow `M7cQ53bNKkUCEHto` (DANG — Central Execution Agent):
- inactive; publication status `not_published`; no active version; 9 nodes;
- Webhook trigger → envelope normalization → envelope-validity gate;
- valid branch → Cloudflare proof verification HTTP node → verification-response binding node → gateway-verified IF;
- only the verified branch calls WF-040 (`031Gf0a1eA3gttHj`);
- invalid/unverified branches terminate at the reject node.
The live graph does **not** call WF-010. Therefore, the WF-010-specific field differences documented in section 3 are not evidence of a defect in the current Central Agent path.

The live Central Agent proof-verification node calls the test Worker endpoint `/v1/gateway/verify`, sending the normalized request fields, gateway proof and candidate security context. The following node checks that the verifier response is successful, `verified === true`, and that returned tenant/user/role/department identity and JTI match the proof and candidate context. The subsequent IF requires all of `securityContext.verified`, `gatewayVerification.verified`, and `gatewayStatus === VERIFIED_GATEWAY`.

## 2. Worker ↔ live Central Agent contract
The Worker `POST /v1/agent/execute`:
- validates the Supabase bearer token and active organization membership;
- accepts tenant ID and idempotency key from request headers;
- normalizes `request`, `operation`, `requestedWorkflowIds`, `requiresKnowledge`, `requestedTools`, and `payload`;
- signs a proof over those normalized fields;
- forwards `requestId`, `securityContext`, `gatewayProof`, `gatewayStatus`, and `traceId` to the n8n webhook.

The live Central Agent normalizer preserves the same signed fields, request ID, proof, candidate security context and gateway status. Its verification HTTP node reconstructs the proof body from the normalized values and sends it to the Worker verifier. The verifier independently reconstructs the canonical request hash, checks the HMAC signature and claims, and consumes the JTI/idempotency pair through the Durable Object replay guard.

Important distinction: the Worker does not include `securityContext.source` or a separate top-level `idempotencyKey`. The **live Central Agent does not require either field**; it binds identity to the cryptographic verifier response and uses `requestId` as the idempotency identifier. The absence of those fields is not a mismatch on this live path.

This is source/graph-level compatibility evidence, not a successful positive end-to-end execution. Both workflows remain unpublished/inactive.

## 3. WF-010 is a separate workflow contract
Live WF-010 (`zIZSPtlPUn2G3x8Q`) is inactive, unpublished, has no active version, and is not called by the live Central Agent graph. Its validator requires `securityContext.source === "cloudflare-gateway"` and, for selected mutating operation labels, a separate top-level `idempotencyKey`.

The Worker envelope does not currently provide those exact WF-010 fields. If WF-010 is ever connected to this ingress, a deliberate, tested mapping or contract revision will be required. Do not patch the Worker with a descriptive `source` field and mistake that for cryptographic trust; proof verification remains authoritative. Do not infer that WF-010 is on the current production path.

## 4. WF-040 downstream graph observations
Live WF-040 (`031Gf0a1eA3gttHj`) is also inactive/unpublished and has no active version. It validates that the Cloudflare verifier result is `VERIFIED`, that the verified identity is present, and that the request ID exists before building its canonical runtime contract.

The graph contains calls to child workflows WF-041 through WF-048. The same workflow also contains explicit module-selection-only logic and an aggregate report that states dynamic module dispatch is not invoked. Tool execution and external side effects remain controlled by its draft logic and child contracts. The graph is not proof of end-to-end functional readiness; child workflow inputs/outputs, approval persistence, dispatcher integration, and failure handling still need a separate contract audit.

## 5. Separate FastAPI Agent Core → n8n path
FastAPI ToolDispatcher sends a different server-to-server envelope:
- `contract_version`, `request_id`, `trace_id`, `organization_id`;
- `actor { user_id, role }`;
- `tool { tool_id, version, workflow_id }`;
- `input` and `execution { idempotency_key, approval_id }`.

N8nAdapter authenticates this request with `X-DANG-Gateway-Key`. This is not the Cloudflare Worker envelope and does not carry its HMAC proof. The adapter integration test uses an HTTP mock; it proves serialization and response parsing, not acceptance by the live Central Agent webhook.

This path must remain a distinct service-to-service trust contract unless deliberately routed through the same authenticated Gateway. A shared key alone does not establish an end-user identity. Safety requires the API to derive TrustedExecutionContext from authenticated Supabase identity/RLS and the receiving service boundary to authenticate the API caller and enforce tenant/actor authorization.

## 6. Required next checks (no changes made)
1. Positive authenticated E2E through the test Worker → live Central Agent webhook → proof verifier → WF-040, using a disposable test organization and user. Verify exact request hash, identity, replay handling, response semantics and no unintended side effects.
2. Compare live WF-040 and child workflow contracts WF-041–WF-048, especially approval state, selected tool identity, execution payload, persistence and result propagation.
3. Decide whether WF-010 is intended to be used. If yes, align its input contract in a dedicated change with tests; if no, label it clearly as an independent workflow template.
4. Decide whether FastAPI Agent Core calls the same Gateway or retains a separately authenticated internal service contract. Do not merge the two envelopes implicitly.
5. Preserve existing dispatcher actor/tenant idempotency fingerprinting, durable Supabase reservations, approval snapshots, output schema validation and execution persistence.

## 7. Phase 07 gate
| Item | Finding | Status |
|---|---|---|
| Worker Supabase identity | User token and active org membership validation present | Source verified; positive E2E pending |
| Worker HMAC proof | Proof signed over normalized request fields | Source verified |
| Central Agent proof verification | Live graph calls Worker verifier before WF-040 | Graph verified; positive E2E pending |
| Proof/body identity binding | Verification node compares returned identity and JTI with proof and candidate context | Source verified |
| WF-010 contract | Different input contract; not called by Central Agent | Separate workflow; mapping needed only if adopted |
| WF-040 child contracts | Multiple child workflow calls and selection-only path | Further audit required |
| FastAPI direct n8n | Separate shared-key envelope | Trust boundary unresolved |
| Production readiness | Workflows unpublished/inactive; no positive E2E | Blocked |

## Outcome
The live Worker → Central Agent → Cloudflare proof verifier → WF-040 contract is structurally aligned at source/graph level. The preliminary suspicion about missing `source` and top-level `idempotencyKey` applies only to WF-010, which is not on the live Central Agent graph. The remaining major gaps are positive E2E evidence, WF-040 child contract integrity, and the separate FastAPI-to-n8n trust boundary. No runtime or production resource was changed.
