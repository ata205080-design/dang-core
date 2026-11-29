# Phase 114 — Provider Usage Event Identity Propagation Design

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source audit and integration design only; no runtime wiring or persistence change.

## Objective

Define how the provider usage receipt added in Phase 113 can be bound to the authenticated DANG request and retained across planning and final-response generation without putting credentials in model/provider payloads or creating a second billing ledger.

## Existing execution path

The inspected source shows:
- `app.py` authenticates the bearer token and passes a trusted execution context and short-lived access token into `AgentCore.handle()`.
- `AgentCore.handle()` calls `Planner.plan()`, then `FinalResponseGenerator.generate()`.
- Both Planner and Responder call the same `ModelRouter.generate()`.
- `GenerationRequest` currently contains messages, task, language, data classification, generation settings, and optional response schema; it has no tenant/request/call identity.
- `ModelRouter` returns the provider response and does not emit a usage observer event.
- Planner and Responder use `response.content` and discard the attached `usage_receipt`.
- The verified bearer token is intentionally not part of `TrustedExecutionContext`; that boundary must remain unchanged.

## Required internal event model

Introduce an internal, non-secret usage context, created by trusted backend code and never from model output:
- organization_id;
- user_id;
- request_id;
- call_id (unique per provider call);
- call_purpose (`planning` or `final_response`);
- attempt number;
- server timestamp.

A normalized usage event should include:
- the trusted usage context;
- provider ID, configured model ID, provider-reported model version;
- provider response ID;
- the Phase 113 `ProviderUsageReceipt`;
- observed_at;
- event status (`verified`, `missing`, `incomplete`, `invalid`).

No prompt text, response text, API key, OAuth token, or external connector secret belongs in this event.

## Recommended propagation

1. AgentCore constructs a per-request usage context from its already authenticated `TrustedExecutionContext`.
2. It creates a distinct call ID and purpose for each model invocation (planning and final response).
3. Planner and Responder pass this internal context through `GenerationRequest`; it is not serialized into the user/model message content or provider HTTP body.
4. ModelRouter receives the provider response and emits a `ProviderUsageEvent` to a narrow observer/sink.
5. The observer records only normalized metadata and does not call BillingService.
6. AgentRunResult may expose aggregate, non-sensitive usage status for internal observability, but must not expose provider pricing or customer debits until the rate and entitlement rules are implemented.

## Security and tenant invariants

- Tenant/user/request IDs originate only from the authenticated backend context.
- A provider receipt cannot choose or overwrite tenant identity.
- Each provider call gets a distinct call ID; retries are separately identifiable and must not be silently collapsed.
- Usage metadata is not equivalent to a charge.
- No service-role key or user bearer token is passed to the provider, observer, or model.
- Provider errors without a final usage receipt remain missing/uncertain and are not estimated.
- The observer must not block a successful model response merely because a future usage store is unavailable; its failure must be surfaced as telemetry/reconciliation state, not trigger another model call.
- Do not persist to a guessed table or add a new ledger. The canonical migration source baseline and durable reconciliation design remain prerequisites.

## Billing separation

This phase must not invoke `BillingService.record_usage` or `record_billing_usage`. The user-approved cost policy remains unchanged. A future billing adapter must:
- consume only verified events;
- apply a current, versioned rate for the exact provider/API surface/model;
- use deterministic idempotency per unique provider call;
- preserve the authenticated RPC contract;
- reconcile provider response evidence and billing state durably before any debit.

## Gate result

**Ready for a narrowly scoped non-billing observer implementation.** Phase 113 now captures Gemini usage metadata at the provider boundary. The missing link is trusted tenant/request/call identity propagation through Planner and Responder. Durable storage and billing remain blocked by the canonical migration recovery and pricing gates.

## Change boundary

No application code, tests, migration, database, BillingService wiring, n8n workflow, Cloudflare Worker, Neon project, secret, pricing catalog, provider call, payment setting, deployment, PR merge, or default branch was changed.
