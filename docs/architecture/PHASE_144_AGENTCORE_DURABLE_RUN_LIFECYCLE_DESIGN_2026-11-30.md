# Phase 144 — AgentCore Durable Run Lifecycle Design

Date: 2026-11-30  
Status: DESIGN ONLY — implementation and runtime cutover blocked

## Purpose

Define the safe boundary between the request-driven AgentCore, durable `agent_runs`, fenced run leases, step/checkpoint persistence, operation outbox, and recovery. This document records observed repository and canonical-database contracts. It does not authorize or perform database writes, migrations, worker activation, deployment, or merge.

## Verified current state

- Canonical Supabase project: `xxcofgrqofonjqrckkze`.
- Live `public.agent_runs` columns include `id` (UUID, generated), `organization_id`, nullable `agent_id`, nullable `user_id`, `request_id` (text, not null), `status` (default `queued`), summaries, provider/model, token/latency/error metadata, `created_at`, and `finished_at`.
- Live status CHECK permits `queued`, `running`, `succeeded`, `blocked`, `failed`, and `cancelled`.
- Live unique key `(organization_id, request_id)` exists. Live primary key is `(id)`; the feature migration `20261126180000_dang_tool_execution_persistence.sql` adds unique `(organization_id,id)` required by later composite foreign keys.
- The repository adapter `SupabaseExecutionPersistence` exposes claim, renew, release, step-recording and resume-state RPC methods. It does not expose a run-create/get-or-create lifecycle method.
- `RecoveryWorker.run_once` claims an existing run, renews its lease during recovery, and releases it in `finally`.
- `AgentCore.handle` currently initializes an in-memory `HarnessSnapshot` with `run_id=context.request_id`. It does not create/load a durable `agent_runs` row, claim a run lease, or persist the Harness snapshot itself.
- Runtime factory constructs `SupabaseExecutionPersistence` for the dispatcher, but does not pass a durable run-lifecycle coordinator into AgentCore.
- Current durable operation acceptance is enabled only when the plan has exactly one tool step and that step has no dependencies. Multi-step plans still use direct dispatcher execution.

## Lifecycle protocol required before production integration

1. **Authenticate and bind scope.** Resolve organization, actor, role, permissions, request ID and trusted request fingerprint from the authenticated request. Never accept tenant/actor identifiers from the plan or model.
2. **Create-or-load run idempotently.** Use the live unique key `(organization_id, request_id)`. A duplicate request must load the same run and compare a server-computed immutable request fingerprint; same ID with different content must conflict. Do not silently overwrite the original request or reset terminal status.
3. **Acquire execution ownership.** Claim the durable run lease before any side effect. A non-acquired result means no execution. The fencing token is mandatory for every step/checkpoint write.
4. **Persist intent before side effect.** Record the planned step identity, exact tool/version, canonical argument fingerprint, idempotency key, approval state and execution boundary before dispatch. The persisted record must distinguish not-started from outcome-unknown.
5. **Execute through the durable operation boundary.** Use the operation ledger/outbox for supported operations. Do not treat an HTTP timeout or worker crash as proof that the external side effect did not happen. Preserve operation IDs and external execution references.
6. **Persist outcome under the active fence.** Record success/failure/unknown with the current lease token. A stale token must never advance or overwrite step state. If outcome persistence fails after a side effect, quarantine as unknown; never blindly repeat.
7. **Checkpoint only safe, validated state.** Checkpoint serialization must not be a post-side-effect failure point that discards an already completed external result. Sensitive output must be represented by approved references/redacted projections, not by weakening secret rejection.
8. **Release/terminalize consistently.** Terminal run states, lease release and operation status must agree. Release must be best-effort but observable; losing lease ownership stops all further work.
9. **Recover with fresh authorization.** Rebuild the remaining plan from durable data; revalidate tenant, actor/role, current tool enablement/version/schema, approval expiry and policy. Never trust serialized permissions or execute a stale plan blindly.

## Critical design decisions

### Request identity is not automatically a durable run identity

The current code uses `context.request_id` as the in-memory Harness run ID. Durable integration must resolve that request ID to the canonical database run UUID. It must not assume they are interchangeable unless the API contract explicitly makes them the same UUID and verifies the row belongs to the organization.

### Exactly-once external effects are not guaranteed

A database transaction cannot atomically commit with an arbitrary external API, MCP server, or external integration provider workflow. The system must use idempotency keys and operation reconciliation. Any crash window after sending a request but before recording its result is `unknown_outcome`, not a safe retry.

### Lease token propagation must be end-to-end

The run lease token must be held by the execution coordinator and passed to every step/checkpoint write. A component that can execute tools without a currently confirmed lease is not eligible for automatic recovery.

### Approval remains a hard boundary

A restored plan must not bypass the approval gate. Re-check the approved decision against the exact tool key/version, payload fingerprint, requester, tenant and expiry before execution.

### Multi-step plans need a separate safe rollout

The existing single-independent-tool durable-acceptance condition is intentionally narrower than general AgentCore plans. Do not widen it by changing the condition alone. Multi-step execution needs durable plan/step state, dependency reconstruction, result references, checkpoint sequencing, and tests for every crash boundary.

## Required implementation order

1. Define a typed `DurableRunCoordinator` protocol and fake implementation for unit tests.
2. Add tests for first request, idempotent duplicate, conflicting duplicate, terminal duplicate, concurrent create, lease busy/lost, stale fence, and request-to-run ID mapping.
3. Implement a Supabase adapter using only verified schema and existing RPC contracts. Add an explicit create/get-or-create method only after the immutable fingerprint storage contract is approved.
4. Integrate AgentCore behind a disabled-by-default feature flag; fail closed if durable mode is requested but run creation/lease acquisition is unavailable.
5. Add pre-side-effect intent persistence and outcome-unknown recovery tests around dispatcher/outbox calls.
6. Add a Harness-aware recovery handler that resumes only remaining safe steps after fresh authorization and approval checks.
7. Run Python tests and full SQL migration replay on a disposable PostgreSQL/Supabase environment reconstructed from the exact seven baseline migrations plus feature migrations.
8. Perform security/RLS/lease-fencing tests, then explicit release gate review.

## Blocking evidence

- Seven canonical baseline migration SQL bodies are absent from the repository. Exact-name GitHub code searches in the connected private repository returned no results for all seven.
- The migration history table stores version/name metadata, not original SQL bodies.
- No disposable full-chain PostgreSQL replay has been proven.
- GitHub Actions runner assignment failures observed on 2026-11-30 had `runner_id=0`, empty runner name and no workflow steps. This does not identify a code/test failure.
- No production Harness-aware recovery handler currently consumes the restored checkpoint.

## Explicit non-actions

- No canonical Supabase schema or data changes.
- No migration application.
- No worker/scheduler activation.
- No production deployment.
- No PR merge.
- No reconstruction or fabrication of missing baseline SQL.

## Acceptance gate

Phase 144 cannot be marked implemented or passed until the run lifecycle coordinator is integrated, crash-window tests pass, full disposable migration replay passes, and recovery is proven to resume safely under a newly acquired lease.


## Implementation checkpoint — 2026-11-30

The first domain-level coordinator contract and fake-store tests have been added on the working branch:

- `apps/api/src/dang/core/durable_run.py`
  - typed `DurableRunStore` protocol with atomic create-or-get and lease-claim boundaries;
  - immutable `DurableRunRecord` and `DurableRunStart` results;
  - server-side request fingerprint derived from request text, language and data classification;
  - tenant, actor, request ID and fingerprint equality checks on returned records;
  - terminal-run short circuit;
  - execution lease required before returning an acquired outcome; missing or mismatched fencing token fails closed.
- `tests/test_durable_run.py`
  - fake-store coverage for acquisition, duplicate request identity, changed-payload conflict, terminal duplicate, busy/not-claimable leases, concurrent create-or-get identity, missing fencing token, and invalid worker/lease configuration.

This is deliberately a domain contract plus fake adapter only. It is **not wired into AgentCore or the runtime**, and no Supabase create/get-or-create adapter exists yet. The canonical database does not currently prove a persisted request-fingerprint column/contract, so no database adapter was guessed or implemented.

The latest test commit was read back from GitHub. A workflow run was returned for the immediately preceding commit, but its job exposed no steps; the latest commit currently has no workflow run returned by the connected commit-runs query. Therefore these tests are **not verified as executed or passing**. Static review found no lines over the configured 100-character Ruff limit; this is not a substitute for running Ruff or pytest.


## Canonical schema confirmation — 2026-11-30

A further read-only inspection of the canonical `public.agent_runs` table confirmed:

- `id`: UUID primary key with `gen_random_uuid()` default.
- `organization_id`: UUID, not null.
- `user_id`: nullable UUID.
- `request_id`: text, not null; unique with `organization_id`.
- `status`: text, not null, default `queued`.
- `request_summary`: nullable text.
- `created_at`: timestamptz, not null, default `now()`.
- `finished_at`: nullable timestamptz.
- No `request_fingerprint` column exists in the live table.
- The organization/request uniqueness constraint is present. The database does not currently enforce actor identity or payload fingerprint as part of this key.

Consequences:

1. The domain coordinator's UUID `request_id` must be mapped deliberately to the live text column; do not assume the database column is UUID-typed.
2. Existing rows cannot be safely distinguished as same-payload retries versus changed-payload reuse using the current live columns alone.
3. `request_summary` must not be repurposed as an integrity fingerprint or raw prompt store.
4. Production create-or-get remains blocked until an additive, reviewed schema/RPC contract persists a cryptographic request fingerprint and actor binding under the organization/request unique identity. This requires a migration based on the verified canonical baseline, which remains unavailable in source form.
5. The current coordinator remains a protocol/fake-store implementation only; no live data was written.

## Latest CI observation — 2026-11-30

The workflow run for commit `97fb76c7c66c59cbbe3399d7860ce78dbc947764` (run `46386604503`) completed as failure in approximately two seconds. Its job reports `runner_id=0`, empty runner name and an empty steps array. No workflow step began. The latest commit `3e1b2faac8d2762ddbdcf96d480a8ed1bfb17e64` has no run returned by the connected commit-runs query. No test pass/fail conclusion can be drawn from this CI evidence.


## Fail-closed state handling — 2026-11-30

The domain coordinator now only attempts lease acquisition for the verified claimable run states `queued` and `running`. Terminal states return without a claim; unknown or unsupported states (including `awaiting_approval`, which is not part of the live status CHECK) return `not_claimable` without attempting a lease. A focused fake-store test covers this rule.

Latest workflow observation for commit `239beaf165825fe128ff22eba52fef58160a60ad`: run `46387078466` failed before any step began. Job `141740000870` has `runner_id=0`, empty runner name and no steps. This is another runner-assignment failure, not evidence that pytest or Ruff ran. Do not treat it as a code-test failure or a pass.

## Live authorization and persistence inspection — 2026-11-30

A further read-only inspection was performed against the canonical DANG Supabase project.

### Observed authorization model

- public.agent_runs has RLS enabled (not forced).
- Its only observed row policy is SELECT for authenticated users: the run's user_id equals auth.uid(), or private.has_org_role(organization_id, ['owner','admin','manager']) is true.
- No INSERT, UPDATE, or DELETE policy was observed for agent_runs.
- public.organization_members has RLS enabled. Its observed SELECT policy exposes a member's own membership row or permits owner/admin/manager role-based visibility. Insert/update/delete policies are restricted to owner/admin and prevent direct owner-role assignment or modification.
- public.organizations has RLS enabled; member SELECT and owner/admin UPDATE policies were observed.
- private.has_org_role(uuid,text[]) is a SECURITY DEFINER SQL helper with a fixed search_path of pg_catalog, public; it checks organization_members for the authenticated UID, active membership status, and an allowed role.
- The queried run-step/lease RPC names (record_agent_run_step, get_agent_run_resume_state, claim_agent_run_lease) were not found in the live database at inspection time. The corresponding feature migrations remain unapplied to the canonical project.

### Consequences for durable AgentCore integration

1. The application cannot safely create or mutate agent_runs through ordinary authenticated table writes under the observed policies. A narrowly scoped server-side RPC contract is required.
2. The RPC must bind the authenticated actor and active organization membership at the database boundary; accepting a caller-supplied actor UUID alone is insufficient.
3. The run identity must atomically bind (organization_id, request_id, actor_id, request_fingerprint) and return explicit created/replayed/conflict outcomes.
4. Lease acquisition must be atomic and return a fencing token plus a timezone-aware expiry. Every durable step/checkpoint write must be fenced by the current lease.
5. The current live schema still has no request_fingerprint column and the queried lease/run-step functions are absent. Therefore no Supabase adapter can be claimed operational, and no direct AgentCore wiring should be enabled yet.
6. No DDL, data writes, policy changes, migration application, or worker activation were performed during this inspection.

### Current source-only hardening

The domain coordinator now validates that an acquired lease contains a fencing token, names the exact configured worker, has a timezone-aware expiry, and has not already expired.

Four focused tests were added for wrong-worker leases, expired leases, naive expiry timestamps, and cross-actor request reuse. These tests are present in source but remain unexecuted until a runner or local test environment is available.
## Lease response boundary hardening — 2026-11-30

The coordinator now validates runtime types at the persistence boundary, not only the static Python annotations. An acquired lease is rejected unless its fencing token is a UUID, its worker ID exactly matches the configured worker, and its expiry is a datetime with timezone information and a future instant.

Three additional focused tests cover a lease for the wrong run ID, a non-UUID fencing token, and a non-datetime expiry. The source and test files were read back from the working branch after both writes.

The latest commit is `f34fc49e3fe7de7b58244bf5b642d50132b71f60`. No workflow run was returned for this commit by the connected PR-run query. The earlier workflow job for commit `8cb668644ce8ece549c4f19a423c100b41b1a238` failed with no reported steps; this is not evidence that the tests ran. All new tests remain unverified.