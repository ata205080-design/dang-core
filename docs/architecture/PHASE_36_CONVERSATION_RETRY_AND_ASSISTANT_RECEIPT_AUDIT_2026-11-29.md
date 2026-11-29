# Phase 36 — Conversation Retry and Assistant Receipt Error-Path Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only review of the active `/v1/agent/run` conversation path, `SupabaseConversationStore._rpc`, `append_message`, the SQL `append_agent_message` receipt behavior, and exception handling around user/assistant message persistence.

No code, SQL, database, CI, n8n, Cloudflare, or production configuration changed. No tests were executed.

## 1. User-message receipt behavior
When conversation memory is enabled, the API appends the user message using the caller's request_id. The SQL function stores a receipt keyed by (conversation_id, request_id, role), checks the content hash on a duplicate, and rejects reuse of the same key with different content. The API catches `ConversationIdempotencyConflict` on this pre-execution path and returns HTTP 409. This is a useful existing safeguard.

## 2. Assistant-message receipt behavior
After AgentCore has completed, the API appends the assistant response using the same request_id and role=assistant. The SQL function similarly rejects the same receipt key when a different assistant response body is presented.

However, the post-execution assistant persistence block catches only `httpx.HTTPError`. The conversation store translates HTTP 409 into `ConversationIdempotencyConflict`, which is not an `httpx.HTTPError`. A differing assistant response on a replay can therefore escape the intended logging/error handling and fail the HTTP request after AgentCore has already executed.

## 3. Retry semantics are not end-to-end idempotent yet
Conversation receipts prevent duplicate message rows, but they do not gate AgentCore execution. The route always invokes AgentCore after the user receipt is found or created. The AgentCore plan is generated again, and its response may differ. Durable tool idempotency may protect an identical tool payload, but a changed plan or arguments can generate a different per-step idempotency key.

Therefore conversation message deduplication is not equivalent to an idempotent Agent Run. The durable run lifecycle and immutable plan replay remain the primary missing control.

## 4. Safe repair direction
- Do not treat the assistant receipt conflict as a successful replay or overwrite the existing assistant message.
- Catch `ConversationIdempotencyConflict` explicitly in the post-execution persistence path and log a structured correlation event; return a stable response only after the durable Agent Run result is available.
- Once durable Agent Run replay exists, return the stored run response for duplicate request IDs and avoid invoking Planner/AgentCore a second time.
- Keep the SQL receipt's content-hash conflict protection.
- Keep request fingerprint binding at the durable Agent Run layer so the same request_id cannot be reused with a different organization/user/message/language/conversation context.

## 5. Tests required
- duplicate same request and same user content returns the same durable run result without a second plan or dispatch
- same request_id with different message, language, tenant, user, or conversation returns conflict
- assistant receipt conflict is caught and does not mask an already committed run result
- crash after user message receipt but before AgentCore run creation can resume
- crash after tool execution but before assistant receipt returns the durable result without re-dispatch
- conversation disabled path has equivalent Agent Run idempotency

## Evidence boundary
This is a source-level error-path audit. No HTTP integration test or database execution was run.
