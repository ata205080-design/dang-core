# Durable Run Identity Contract

## Identity

A durable run is identified by the tuple:

- `organization_id`
- `actor_id`
- `request_id`

The database enforces one run per `(organization_id, request_id)`. Replays must return the same run only when the actor and immutable request fingerprint also match. Reusing a request ID with a different actor or execution input is a conflict, not a retry.

## Fingerprint version 2

The server computes a canonical SHA-256 fingerprint over:

- User request text
- Response language
- Data classification
- Retrieved knowledge context supplied to planning
- Conversation context supplied to planning

The stored value is `sha256:v2:<64 lowercase hex characters>`. Raw prompts and context are not stored in the identity column. The digest is an idempotency comparison value, not encryption or anonymization; low-entropy input can still be guessed offline, so access to run metadata remains restricted.

The persistence adapter continues to accept the previous `sha256:v1:` representation for compatibility with any already-created records. New fingerprints are emitted as v2. The additive SQL migration accepts both versions so old records remain readable while new requests bind all known planning context.

## Trust boundary

The RPC is executable only by `service_role`; `anon` and `authenticated` cannot call it. The SECURITY DEFINER function still checks that the supplied actor is an active member of the supplied organization. The actor ID must originate from verified server-side identity context and must never be accepted from model output or an untrusted request body.

## Lifecycle building blocks implemented

The backend now includes these separately testable building blocks:

- Atomic actor-bound create-or-replay with immutable request fingerprint.
- Fenced run lease claim, renewal, and release RPCs.
- Fenced run-step persistence and append-only Harness checkpoint snapshots.
- A terminal completion RPC that locks the run, verifies the current worker/token/expiry, writes one of the canonical terminal statuses (`succeeded`, `blocked`, `failed`, or `cancelled`), and expires the lease in the same transaction.
- Python persistence and coordinator methods for lease renewal, atomic suspension, and terminal completion. Suspension validates tenant/run/actor/request identity and the active fencing token, writes a monotonic checkpoint version, transitions `agent_runs.status` to `waiting_for_approval`, `waiting_for_user`, or `paused`, and expires the lease in one database transaction. This prevents a suspended run from remaining claimable as `running`. The Harness snapshot version must also advance beyond the previously persisted snapshot; missing or stale version fields are rejected.
- Terminal completion now aligns with the canonical `agent_runs.status` values: Harness `COMPLETED` → `succeeded`, `FAILED` → `failed`, `REJECTED` → `blocked`, `CANCELLED` → `cancelled`, and `UNKNOWN_OUTCOME` → `blocked`. Every non-success terminal status requires a non-empty error code; unknown external outcomes are never represented as success.

The terminal completion SQL contract has a disposable-database test for successful completion, failed completion, stale-token rejection, duplicate terminal completion, null/unsupported status rejection, and atomic lease expiry. Python contract tests cover RPC payloads, validation, lease renewal, and completion coordination. These tests are committed but have not yet been observed running because the current GitHub Actions jobs fail before their first step.

## Lifecycle integration gate

Creating a durable identity is not equivalent to executing a durable run. Before AgentCore uses this store, the runtime must:

1. Create or replay the actor-bound run.
2. Acquire a valid lease and fencing token.
3. Use the database run UUID, never the HTTP request UUID, as the Harness run ID.
4. Persist checkpoints and step transitions under the active fencing token.
5. Persist the terminal state or complete waiting checkpoint/metadata under the same lease contract. Map Harness terminal states only through the reviewed canonical status mapping; non-success outcomes require an error code.
6. For nonterminal suspension, use the atomic `suspend_agent_run` RPC: persist the checkpoint, transition the run to a non-claimable waiting status, and expire the exact lease in one transaction.
7. Restore only tenant-scoped, version-valid checkpoints and avoid replaying completed external side effects.

Until those lifecycle operations are wired and tested end-to-end, the durable run identity feature remains infrastructure-only and is not advertised as production execution recovery.


- The atomic suspension contract is implemented by `20261130140000_dang_durable_run_atomic_suspension.sql`. It adds a tenant-scoped `agent_run_checkpoints` table with service-role-only access, expands the run status check with three non-claimable waiting states, and exposes `suspend_agent_run(...)`.
- `claim_agent_run` continues to claim only `queued` and `running`. A waiting run cannot be claimed until a separate authenticated, version-fenced resume transition is implemented and explicitly invoked.


## Atomic resume contract

- Generic resume is limited to actor-owned `waiting_for_user` and `paused` runs. `waiting_for_approval` must pass through the dedicated approval gate and cannot use this RPC.
- `resume_agent_run(...)` requires the authenticated actor, tenant/run/request identity, expected checkpoint version, expected Harness snapshot version, worker identity, lease duration, and an idempotency key.
- The database rechecks active organization membership and exact run ownership; managers cannot resume another actor's work as that actor.
- Resume serializes the tenant/idempotency key, validates the stored checkpoint and both versions, replaces the expired lease with a fresh fencing token, advances the Harness snapshot to `running`, changes the run status to `running`, records a resume-idempotency row, and appends `agent_run.resumed` to the audit log in one transaction.
- A retry with the same key and identical request returns the same still-active fencing token; reusing the key with changed identity/version/worker data is rejected. If the lease has expired or been replaced, the old idempotency request cannot revive it. The coordinator also permits a retry after reloading the run row in `running` state; the database replays the prior key before considering a new waiting-state transition. The RPC also returns the exact resumed Harness snapshot; the coordinator validates tenant/run/actor/request identity, `running` state, and the incremented snapshot version before exposing the acquired run.
- The coordinator accepts actor identity only as an explicit argument from the authenticated server context. The database independently validates membership and run ownership.
- Disposable SQL coverage verifies fresh fencing, monotonic snapshot version, replay behavior, audit uniqueness, stale version rejection, and that approval waits remain non-resumable through the generic path.

The resume migration is `20261130150000_dang_durable_run_atomic_resume.sql`. It is source-only until full ordered disposable replay and CI validation pass; it has not been applied to the canonical Supabase project.


## Phase 168 — Suspension/resume consistency review

- Repaired the atomic suspension migration's snapshot-version guard so it requires a complete non-negative integer string and raises the intended validation error. Removed a duplicated, unreachable SQL fragment that had been appended after the transaction's first `COMMIT`.
- Kept the checkpoint row's relational `state` synchronized with its JSON snapshot during resume. The resume migration now permits the internal `running` checkpoint state, updates it atomically with the snapshot and run status, and requires that state on idempotent replay.
- Extended the disposable resume contract test to assert the relational checkpoint state is `running` after a successful resume.
- Static source review confirms the fixture defines the audit-event columns used by the resume RPC, and the ordered PostgreSQL workflow applies the prerequisite composite run key and lease migrations before suspension/resume.

### Validation gate

- These changes remain source-only. No canonical Supabase migration or production data was changed.
- PostgreSQL 17 execution is still unverified: the latest workflow jobs terminate before reporting executable steps (`steps: null`, no logs). This is a runner/provisioning-level observation, not a SQL pass or a source-level failure diagnosis.
- The historical seven-file baseline remains unrecovered; the disposable bootstrap fixture is not promoted as a substitute for those canonical migrations.
- AgentCore remains intentionally disconnected until ordered PostgreSQL replay, Python tests, and the authenticated end-to-end lifecycle are verified.


## Phase 169 — Snapshot version range hardening

- Added an explicit PostgreSQL `integer` upper bound to suspension snapshot versions before the SQL cast, while retaining strict digit-only validation.
- Resume now rejects `expected_snapshot_version >= 2147483647` before incrementing the persisted version, preventing integer overflow in the atomic JSON snapshot update and replay comparison.
- Mirrored the same upper bound in the Python coordinator and Supabase persistence adapter so invalid versions fail before an RPC call.
- Added SQL negative cases for out-of-range suspension and resume versions, plus Python coordinator/adapter validation cases.

- Applied the same integer-range contract to the Python suspension coordinator and Supabase adapter, and updated valid suspension test fixtures to provide an explicit snapshot version. Added negative Python tests for out-of-range suspension versions.
### Validation gate

- Source read-back confirms the SQL, Python, and test changes are present on the feature branch.
- GitHub Actions continues to fail before executing job steps. Durable Run PostgreSQL run `46499241605` (retry attempt 2) and Python Quality run `46499774592` both report `runner_id: 0`, empty steps, and no logs; therefore PostgreSQL, pytest, and Ruff remain unverified.
- No production database, deployment, merge, or AgentCore runtime wiring was changed.


## Phase 170 — Checkpoint version range parity

- Extended the PostgreSQL `integer` range checks to checkpoint versions in both the coordinator and Supabase persistence adapter, covering suspend and resume before RPC dispatch.
- Kept the existing required/positive-version error contract for zero or missing versions while returning a distinct out-of-range error for values above `2147483647`.
- Added Python negative tests for out-of-range checkpoint versions in coordinator and adapter paths. Updated successful suspension fixtures to provide explicit snapshot versions so they satisfy the real SQL contract.

### Validation gate

- Static read-back confirms the new bounds and tests are present. Python Quality run `46500170277` retry attempt 2 again ended with `runner_id: 0`, empty steps, and no logs. PostgreSQL/Python execution remains blocked before runner allocation; no test pass is claimed.
- AgentCore remains intentionally disconnected until the PostgreSQL 17 and Python suites can run successfully against the ordered disposable schema.

## Phase 171 — PostgreSQL 17 CI alignment

- Expanded the dedicated Durable Run PostgreSQL Contract pull-request branch filter to include `feature/**`, matching PR #7's feature-branch base while preserving `main`.
- Upgraded the PostgreSQL service used by Python Quality from `pgvector/pgvector:pg16` to `pgvector/pg17`, so its full Python/SQL job targets the same PostgreSQL major version as the dedicated Durable Run contract.
- Read-back confirmed both workflow files contain the intended PostgreSQL 17 and feature-branch settings.

### Validation gate

- The commit-triggered Python Quality, Squid Egress Proxy Runtime, and Google Play RTDN Ordering SQL jobs still terminate with empty step lists and no logs. The dedicated Durable Run PostgreSQL workflow did not appear in the run list for this commit; its execution is not claimed.
- Local execution remains unavailable because the container cannot resolve `github.com`. PostgreSQL replay, pytest, Ruff, and proxy runtime validation remain unverified.
- No production Supabase changes, deployment, external activation, AgentCore wiring, or merge occurred.


### Phase 171 CI follow-up — latest-head retry evidence

A follow-up API read after the initial Phase 171 note found that the dedicated Durable Run PostgreSQL workflow had in fact been registered and run for head `7a5996d99d8c759228bac7d28402f23adf23634c`. The earlier statement that it did not appear reflected the first run-list observation and is superseded by this follow-up.

- Durable Run PostgreSQL Contract: run `46501856455`, job `142141687889`; manual job retry `142143504248`. Both attempts ended in failure with no reported steps and no downloadable logs.
- Python Quality: run `46501856396`, job `142141687752`; manual job retry `142143514406`. Both attempts ended in failure with no reported steps and no downloadable logs.
- Squid Egress Proxy Runtime: run `46501856285`, job `142141688909`; manual job retry `142143539918`. Both attempts ended in failure with no reported steps and no downloadable logs.
- The log download endpoint returned GitHub `BlobNotFound` (404) for each retried job. The available job records report `steps: null`; they do not establish that checkout, pytest, Ruff, PostgreSQL replay, or the Squid runtime probe started.

The retries were accepted by GitHub but did not resolve the pre-step failure. Its precise cause is not exposed by the available job/log responses; do not attribute it to a specific billing, policy, or source-code issue without further evidence. The PostgreSQL 17, Python, and proxy validation gates therefore remain open.
