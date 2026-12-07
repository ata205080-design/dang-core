# Phase 145 — AgentCore Durable Run Integration Gate

Date: 2026-11-30
Status: **BLOCKED — design contract only; no runtime cutover**

## Decision

Do not connect `DurableRunCoordinator` to `AgentCore.handle` yet. The current domain coordinator is useful, but the live persistence contract cannot safely provide the identity guarantees that the coordinator requires. A partially wired implementation would create the appearance of durability while leaving request replay, actor binding, and side-effect recovery ambiguous.

This decision is intentionally non-breaking:
- Existing AgentCore request handling remains unchanged.
- The transactional operation ledger/outbox remains a separate, opt-in execution path.
- Recovery worker and Harness checkpoint code remain opt-in and do not become a substitute for run creation.
- No live database migration, DDL, data write, worker activation, or deployment is authorized by this document.

## Verified compatibility gaps

The canonical DANG Supabase project was inspected read-only. The observed `public.agent_runs` contract has:
- `id uuid` primary key;
- `organization_id uuid NOT NULL`;
- `user_id uuid NULL`;
- `request_id text NOT NULL`;
- `status text NOT NULL`, with the observed status constraint limited to `queued`, `running`, `succeeded`, `blocked`, `failed`, and `cancelled`;
- unique key `(organization_id, request_id)`;
- no `request_fingerprint` column.

The current domain coordinator expects a UUID request identity and verifies organization, actor, request identity, and a canonical request fingerprint. The live uniqueness key does not bind the actor or payload fingerprint. Reusing `request_summary` for a fingerprint is prohibited: it is not a documented cryptographic identity field and must not become a raw-prompt storage workaround.

The repository also lacks the seven canonical baseline migration bodies listed in the migration reconciliation report. Those bodies must be recovered from an authoritative source before preparing a safe additive migration against the real baseline. Reconstructing them from live schema guesses is not acceptable.

## Required persistence contract before AgentCore wiring

A future additive migration and RPC contract must provide all of the following atomically:

1. **Tenant + actor binding** — the run identity is scoped to organization and authenticated actor, with actor membership validated server-side.
2. **Request replay protection** — persist a versioned SHA-256 fingerprint of canonical request inputs (not the raw prompt); same identity + same fingerprint replays the original run, while same identity + different fingerprint returns a conflict.
3. **Atomic create-or-get** — concurrent duplicate requests must return one authoritative run identity without creating duplicate runs.
4. **Status compatibility** — define a documented mapping between Harness states and the database CHECK values. Approval waits and user waits must not be forced into an invented database state.
5. **Lease fencing** — every worker mutation of run/step state must require the current lease token and generation; stale workers must be unable to overwrite newer state.
6. **Step intent/outcome boundary** — record an idempotent step intent before an external side effect, then persist a definitive result or quarantine an ambiguous outcome. Never blindly replay a step whose external result is unknown.
7. **Checkpoint safety** — checkpoint payloads must be bounded, versioned, tenant/run-bound, and free of credentials, bearer tokens, raw secrets, and unreviewed external result blobs.
8. **Least privilege** — client roles cannot write run/lease/checkpoint tables directly; only reviewed RPCs and the intended server identity may perform mutations.
9. **Concurrency and rollback tests** — disposable PostgreSQL replay must prove atomic acceptance, conflicting payload rejection, actor isolation, lease takeover, stale-token rejection, and crash recovery.

## Intended AgentCore integration sequence

The integration must be introduced behind an explicit disabled-by-default runtime capability and only enabled after the database and test gates pass.

1. Authenticate and resolve active organization membership.
2. Canonicalize request identity and compute the versioned fingerprint in memory.
3. Call atomic create-or-get before RAG, planning, or any tool side effect.
4. On replay, return or resume the authoritative existing run; do not create a second execution.
5. Acquire a fenced lease before mutable execution.
6. Persist step intent and idempotency identity before dispatch.
7. Persist successful/failed outcomes after dispatch; quarantine ambiguous outcomes.
8. Save Harness checkpoint only after the step result has been safely classified.
9. Map approval/user waits to explicit non-claimable states supported by the reviewed database contract.
10. Release the lease only after terminal persistence is confirmed. If confirmation is absent, leave ownership to expire/reconcile and do not claim a clean completion.

## Existing component boundaries

- `AgentCore.handle` currently uses `context.request_id` as its in-memory Harness run ID. It does not create or load an `agent_runs` row and does not use the checkpoint store.
- `runtime_factory.build_agent_core_runtime` wires the execution persistence adapter into `ToolDispatcher`, but does not wire the durable run coordinator/checkpoint store.
- `SupabaseHarnessCheckpointStore` appends versioned checkpoint metadata using the existing run-step RPCs and requires an existing run plus active lease.
- `ResumeEnvelope` validation is standalone and is not called by AgentCore. Its strict secret filtering must be considered before integration because encoding can fail after an external side effect.
- The operation ledger/outbox is a distinct transactional operation acceptance mechanism. It must not be treated as proof that the whole AgentCore run lifecycle is durable.

## Release gates

| Gate | Required evidence | Current state |
|---|---|---|
| Canonical migration baseline | All baseline SQL bodies recovered and checksum/reconciliation reviewed | BLOCKED |
| Additive schema/RPC | Reviewed migration with actor + fingerprint binding | NOT STARTED |
| Disposable PostgreSQL replay | Full migration chain and concurrency/fencing SQL tests pass | NOT VERIFIED |
| Python tests | Relevant suite passes on an assigned runner or reproducible local environment | NOT VERIFIED |
| AgentCore integration | Feature-flagged integration tests cover replay, waits, crash, and side-effect ambiguity | NOT STARTED |
| Production activation | Explicit owner approval after all prior gates | NOT AUTHORIZED |

## Next implementation task

Recover the authoritative missing baseline migration sources. Then draft (not apply) the smallest additive migration and RPC contract for actor-bound request fingerprints and atomic create-or-get. Only after disposable PostgreSQL replay passes should the runtime adapter and AgentCore feature flag be implemented.

## Non-goals

This phase does not implement continuous model retraining, alter the RAG corpus, introduce voice/STT/TTS, change provider selection, activate external integration provider, or modify the canonical Supabase project.


## Superseding implementation update — 2026-12-07

This document records the historical Phase 145 blocker as it stood on 2026-11-30. Its baseline-source blocker has since been superseded: the seven DANG baseline migrations were reconstructed from the canonical DANG live catalog and verified by disposable PostgreSQL replay (see Phase 155 update). Phase 156 then added actor-bound, fingerprinted atomic run create-or-get and passed its disposable SQL/Python CI gates. Phase 157 added fenced atomic terminal completion plus same-transaction lease release and passed its disposable SQL/Python CI gates.

The core runtime integration gate remains open. `AgentCore.handle` still does not create/replay durable runs, claim/renew leases, persist foreground checkpoints, or resume from a Harness-aware recovery handler. No live migration, runtime activation, deployment, or merge is implied by these repository-only phases.
