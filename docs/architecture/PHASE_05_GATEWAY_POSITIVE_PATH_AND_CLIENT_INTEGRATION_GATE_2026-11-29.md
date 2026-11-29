# Phase 05 — Gateway Positive-Path and Client Integration Gate
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Purpose
Record the remaining integration evidence required to move from negative-path security checks to a safe authenticated business-operation test. This phase is documentation-only. No test workflow was activated and no request capable of executing a business operation was sent.

## 1. What is proven at source/contract level
- The test Worker route POST /v1/agent/execute calls Supabase Auth /auth/v1/user and uses the returned user ID as identity.
- It performs a user-token/RLS-scoped organization_members lookup constrained by both organization_id and authenticated user_id, requires one active membership, and derives role/department from the database row.
- The Worker signs a short-lived HMAC gateway proof and forwards to the configured HTTPS n8n endpoint with a shared gateway header.
- POST /v1/gateway/verify verifies the HMAC proof and consumes the JTI using the GatewayReplayGuard Durable Object.
- Contract tests inspect Supabase identity use, tenant/user filtering, role derivation, HMAC canonical fields, body size bounds, exact webhook host/path restrictions, workflow rejection branch, and credential-reference alignment.
- The live negative-path evidence rejects malformed claims and forged HMAC proofs. Those executions prove rejection behavior only.

## 2. Positive-path blocker
The Worker defaults to:
https://ata66.app.n8n.cloud/webhook-test/dang-agent-core

The repository README explicitly records that the webhook-test URL works only while n8n is actively listening for a test execution in the editor. The Central Agent workflow is inactive/unpublished and has no active version. Therefore, a normal positive request cannot be treated as an always-available integration test endpoint. The production /webhook/ path requires activation, which is not authorized.

No positive authenticated Supabase-user → Cloudflare Worker → n8n → WF-040 execution has been proven. Do not infer success from the negative executions, source-level tests, or the Worker deployment.

## 3. Required safe test sequence
A positive test requires a disposable, non-production test organization and test user, with an active membership and no production customer data. Credentials must be configured out of band and never pasted into ChatGPT, GitHub, workflow exports, or logs.

Before a test:
1. Confirm a dedicated test organization and user exist in the canonical DANG Supabase project.
2. Confirm membership is active and its role is the intended least-privilege test role.
3. Confirm the test Worker points only to the isolated test environment and its test HMAC/webhook secrets match the n8n credential reference.
4. Confirm the n8n test editor is listening for the test webhook and the exact Central Agent workflow is the intended test draft.
5. Use a harmless read-only tool operation with a unique idempotency key and explicit expected output. Do not use a customer-facing, billing, write, messaging, or destructive operation.
6. Verify the Cloudflare request, HMAC verifier response, n8n execution, tenant/user/role binding, and final businessOperationExecuted value. Preserve redacted evidence only.
7. Repeat with invalid token, cross-tenant membership, expired proof, replayed JTI, mismatched idempotency key, and n8n timeout. Each must fail closed.

The user must separately authorize any temporary n8n test-listening/activation action if the workflow state must be changed. Do not perform that action under the general instruction to continue.

## 4. Legacy Neon route and mobile client
- The test Worker still has a separate legacy /v1/conversations[/<uuid>/messages] route using Neon Auth issuer/JWKS and Neon Hyperdrive database function dang.accept_gateway_context.
- The Supabase migration applies to /v1/agent/execute only. Removing or redirecting the legacy conversation route before caller inventory risks breaking the mobile client.
- The connected GitHub account exposed only ata205080-design/dang-core in the repository listing. No separate mobile client repository was available for reference search.
- Consequently, no conclusion can be made about active mobile callers, app token issuer, or whether the app currently targets the Neon conversation route. Do not remove the legacy route until the mobile client source or runtime request telemetry has been inspected.

## 5. CI and test execution status
- Existing tests are source/contract tests. They do not prove a real Supabase token, live RLS result, Cloudflare positive request, or n8n business execution.
- The previously inspected GitHub Actions failures terminated before runner steps/logs were available. They are runner/job-start failures, not evidence that application tests failed or passed.
- A green CI run with visible runner steps is still required. Avoid unnecessary heavy reruns until Actions quota/runner availability is checked.

## 6. Release gate
| Gate | Status |
|---|---|
| Supabase Auth source path | Implemented in test Worker |
| RLS-scoped tenant/user membership source path | Implemented in test Worker |
| HMAC proof and replay verifier | Implemented; negative paths observed |
| Forged/malformed proof rejection | Observed |
| Valid Supabase token positive path | Not proven |
| Positive n8n webhook reception | Not proven; test webhook requires active editor listener |
| WF-040 harmless read-only execution | Not proven |
| Replay/idempotency positive/negative matrix | Partial; full E2E not proven |
| Legacy Neon mobile caller inventory | Blocked by unavailable mobile repo/source |
| Production release | Not approved |

## Outcome
Phase 05 is an explicit hold at the positive-path integration gate. This is not a request to rebuild the Gateway or n8n system. The existing modules remain unchanged. The next safe work is to obtain source visibility for the mobile client and prepare a disposable test identity/read-only operation. No production service, database, secret, workflow state, or deployment was changed.
