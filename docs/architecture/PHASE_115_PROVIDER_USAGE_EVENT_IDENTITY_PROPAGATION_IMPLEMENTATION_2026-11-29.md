# Phase 115 — Provider Usage Event Identity Propagation Implementation

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source implementation and fetch-back verification complete; tests not executed; no persistence or billing enabled.

## Objective

Carry the provider-reported Gemini usage receipt from the existing provider adapter through ModelRouter, Planner, Responder, and AgentCore, bound to authenticated tenant/user/request identity. Do not send this identity to Gemini or external tools. Do not invoke billing.

## Implemented changes

### 1. Internal identity and event contracts

File: `apps/api/src/dang/providers/contracts.py`

Added:
- `ProviderUsageContext`: organization ID, user ID, request ID, unique provider call ID, and call purpose (`planning` or `final_response`).
- `ProviderUsageEvent`: trusted context, provider/model identity, provider response/model version, receipt, and UTC observation timestamp.
- `GenerationRequest.usage_context` and `GenerationResponse.usage_event` as optional backward-compatible fields.

The context/event are internal typed objects. They are not added to ChatMessage, prompt JSON, or provider request serialization.

### 2. Trusted event binding in ModelRouter

File: `apps/api/src/dang/providers/routing.py`

After the selected provider returns:
- ModelRouter first clears any adapter-supplied `usage_event`, preventing a provider adapter from injecting or overriding tenant identity.
- If the request has trusted usage context and the response contains a usage receipt, ModelRouter creates the event itself.
- The event uses the authenticated context attached by AgentCore and the actual returned provider/model/receipt.
- Observation time is timezone-aware UTC.
- No context or no receipt means no event is emitted.

Fallback behavior remains unchanged: the event is attached only to the provider response that actually succeeds.

### 3. Planner and final response propagation

Files:
- `apps/api/src/dang/planner/planner.py`
- `apps/api/src/dang/core/responder.py`

Both components accept optional trusted usage context and a per-request event collection. They pass context through the internal GenerationRequest and append the ModelRouter-created event to that collection. Existing callers remain compatible because the new parameters are optional.

### 4. AgentCore request identity

File: `apps/api/src/dang/core/agent.py`

AgentCore creates two distinct contexts from its authenticated `TrustedExecutionContext`:
- planning call;
- final-response call.

Both share the authenticated organization, user, and request IDs, but receive different server-generated call IDs. AgentCore collects events in a per-request in-memory list and exposes them on the internal `AgentRunResult.usage_events` field, including early returned execution outcomes after planning.

The verified bearer token is not passed to Planner, Responder, ModelRouter, ProviderUsageContext, ProviderUsageEvent, or Gemini. It remains limited to the existing authorized knowledge/billing call boundaries.

The existing HTTP response in `app.py` explicitly selects response fields and does not serialize `usage_events`; no tenant/provider usage metadata is exposed to the client by this change.

## Regression tests added

- `tests/test_agent_core.py`: checks organization/user/request binding, distinct planning and final-response call IDs, call-purpose values, shared per-request event collection, and absence of bearer-token propagation to Planner/Responder.
- `tests/test_llm_providers.py`: checks that the ModelRouter-created event contains the trusted context and verified Gemini receipt, and that organization/user/request/call IDs do not appear in the outbound Gemini HTTP body.

Tests use existing fakes and `httpx.MockTransport`; no live provider call is required.

## Fetch-back verification

All changed source and test files were fetched again from the target branch after writing:
- `apps/api/src/dang/providers/contracts.py`: blob `4de38fbe65ec4930fc21b9cf4dc3a107d1f6021f`
- `apps/api/src/dang/providers/routing.py`: blob `dca845399381c193c3acda184ca48044a622c541`
- `apps/api/src/dang/planner/planner.py`: blob `31362bf5c6a6f7a944ad44790e91fe4ddf95eb82`
- `apps/api/src/dang/core/responder.py`: blob `7f26a9907b5c71ba14bbb0144bcef24af56c22a7`
- `apps/api/src/dang/core/agent.py`: blob `2f5b2f5445417bccb8d77a16db8205811841e919`
- `tests/test_agent_core.py`: blob `460352811f35a4f6df3e45a4caa8898e4fb7a32b`
- `tests/test_llm_providers.py`: blob `90d07f501f671a61fcc59a1c5da3c1c7e2ed1e9b`

The expected contract, routing, propagation, identity isolation, and regression test markers were verified in the fetched content.

## Test and CI status

- Regression tests were added; no local test runner was available in this work session.
- The branch push triggered GitHub Actions. DANG Python CI run `46289289184` was rerun (attempt 2); both the `test` job and `Canonical baseline source gate` failed.
- Python Quality run `46289289187` also reported failure in its `test` and `Canonical baseline source gate` jobs.
- The separate Google Play RTDN Ordering SQL run `46289289194` failed as well; this workflow is outside the Phase 115 changes.
- GitHub job-log downloads returned `BlobNotFound`, and the job-step endpoint returned no step details, so the exact test failure cannot be responsibly attributed to the Phase 115 edits or to the pre-existing baseline gate from available evidence.
- The canonical migration baseline is already known to be incomplete; its gate failure is consistent with that previously documented blocker, but the test-job failure remains undiagnosed.
- Therefore this phase is **implemented but CI-failing / not test-passed**. Do not describe it as CI-green. The next step is to recover accessible CI diagnostics and isolate the failing tests before adding more runtime work.

## Deliberate limitations

This is an in-memory, per-request event path only:
- no durable event storage;
- no queue/outbox or reconciliation state;
- no BillingService call;
- no Supabase RPC or schema change;
- no rate catalog or money calculation;
- no automatic debit.

Events can be lost when the process exits, and exceptional paths that raise rather than return an AgentRunResult do not provide a durable capture. These are known limitations, not grounds to invent a table or enable billing while the canonical migration baseline is still unrecovered.

## Next gate

Phase 116 should review test execution and add a non-billing event collector/observer boundary only if needed. Durable persistence remains blocked until the missing canonical migration sources are recovered and the reconciliation lifecycle is verified. Charging remains separately gated by active rates, cost evidence, and the approved user policy.

## Change boundary

No database, migration, Supabase, n8n, Cloudflare, Neon, payment, pricing, secret, production deployment, PR merge, or default branch was changed. No provider call or customer charge was made.
