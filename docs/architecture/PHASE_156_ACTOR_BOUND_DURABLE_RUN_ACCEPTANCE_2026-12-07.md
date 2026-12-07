# Phase 156 — Actor-Bound Durable Agent Run Acceptance

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN DISPOSABLE CI — not production-enabled**

## Purpose

Add the missing atomic create-or-get persistence contract required before the existing AgentCore/Harness lifecycle can be wired to durable runs. This is additive and preserves AgentCore, Planner, Guardrails, RAG, ToolDispatcher, operation ledger/outbox, run-step persistence, leases, checkpoints, and recovery components.

## Added contract

The new forward-only source migration `20261207100000_dang_actor_bound_agent_run_acceptance.sql`:

- Adds nullable `request_fingerprint_version` and `request_fingerprint` columns to `public.agent_runs`; existing rows remain readable and are not silently assigned fabricated fingerprints.
- Enforces that the fingerprint columns are either both null (legacy row) or both valid (version 1–10 and lowercase SHA-256 hex).
- Adds service-role-only `public.create_or_get_agent_run`.
- Requires an active organization membership for the supplied actor.
- Creates one queued run using the existing `(organization_id, request_id)` uniqueness boundary.
- Returns the same run only when actor and fingerprint version/value match.
- Returns non-identifying conflict outcomes for cross-actor reuse or changed request content.
- Stores only a digest, never the raw prompt or conversation content.

## Application adapter

`SupabaseExecutionPersistence.create_or_get_agent_run` validates the request fingerprint and version before calling the RPC. It parses created/replayed/conflict/actor-conflict outcomes and fails closed on malformed or incomplete responses.

## Verification added

- Python adapter tests cover the RPC envelope, successful creation, replay, actor/fingerprint conflict handling, and local input validation.
- Disposable PostgreSQL CI applies the migration and runs `supabase/tests/agent_run_acceptance.sql`, covering creation, same-identity replay, changed-fingerprint conflict, cross-actor conflict, suspended-member rejection, and privilege boundaries.
- Confirmed successful GitHub Actions run: Python Quality `47774785445` (test + baseline-replay jobs both successful). The Python test step completed with the suite green; the actor-bound SQL migration and acceptance test steps both completed successfully.
- Confirmed successful Squid Egress Proxy Runtime run: `47774785601`.
- The migration is not applied to the live DANG Supabase project by this phase.

## Explicitly not yet complete

This is only the first persistence prerequisite. AgentCore is still not wired to:
1. Compute the canonical request fingerprint and call create-or-get before RAG/planning.
2. Acquire and renew the run lease across the foreground lifecycle.
3. Persist versioned checkpoints at safe transition boundaries.
4. Persist terminal status and release the lease only after confirmed terminal persistence.
5. Resume the exact next safe plan step through Harness-aware recovery.

Those integrations require end-to-end crash-boundary tests and remain disabled until all gates pass. No production migration, deployment, secret change, worker activation, scheduler activation, or PR merge is performed here.
