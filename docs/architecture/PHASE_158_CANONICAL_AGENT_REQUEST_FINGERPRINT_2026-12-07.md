# Phase 158 — Canonical Agent Request Fingerprint

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN CI — not wired into AgentCore**

## Purpose

Provide a deterministic, versioned request digest for Phase 156's actor-bound `create_or_get_agent_run` contract. The digest must be computed before RAG/planning, bind every caller-controlled input that can change the plan, and never persist raw prompt/context data.

## Added implementation

`apps/api/src/dang/core/request_fingerprint.py` adds `canonical_agent_request_fingerprint`.

- Canonical JSON uses sorted keys, compact separators, UTF-8, and stable Unicode handling.
- Fingerprint version is explicit and currently `1`.
- Inputs include user request, normalized language, data classification, caller-supplied knowledge context, and conversation context.
- Input field and aggregate byte limits are enforced before hashing.
- Returns only `(version, lowercase SHA-256 hex digest)`.
- The API deliberately does not accept access tokens, trace IDs, retrieved RAG results, tool arguments, or tool outputs.
- Raw request/context values are never written to the durable fingerprint column.

## Tests

`tests/test_agent_request_fingerprint.py` covers deterministic output, language normalization, sensitivity to every included input, version/digest shape, invalid classification/language, and oversized context rejection.

## Verification

Confirmed successful GitHub Actions runs for commit `32c53dcc56cc92a62f68db72c0f5304d76be7d98`:
- Python Quality `47775791249`: test and baseline-replay jobs completed successfully; Python tests, lint, all feature SQL migrations/tests, and baseline replay passed.
- Squid Egress Proxy Runtime `47775791254`: completed successfully.

## Explicit non-integration boundary

This helper is not yet called by `AgentCore.handle`. The current request path still uses the in-memory Harness lifecycle. Phase 159 must introduce an opt-in/disabled-by-default orchestration boundary that performs create-or-get before RAG/planning, acquires the run lease, and fails closed on replay/conflict/lease-busy outcomes. It must not dispatch any tool until durable run ownership and step-intent persistence are established.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
