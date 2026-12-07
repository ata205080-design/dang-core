# Phase 143 — Durable Harness Checkpoint Store

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Implemented

- Added `SupabaseHarnessCheckpointStore` over the existing `get_agent_run_resume_state` and `record_agent_run_step` RPC contracts.
- Checkpoints are appended as `harness.checkpoint.v1` run-step records; existing tool-step rows are not overwritten.
- Each write requires a caller-supplied UUID lease token. The existing database trigger and RPC contract enforce active run-lease fencing at the write boundary.
- The next append index is derived from the tenant-scoped, contiguous run-step state. A single active lease owner is required to avoid concurrent index allocation.
- The checkpoint payload limit is 48 KiB to leave headroom for PostgreSQL JSONB storage overhead under the existing 64 KiB database guard.
- Recovery planning explicitly skips `harness.checkpoint.v1` metadata rows while preserving their real step indexes, so snapshots are not mistaken for executable plan steps.
- Snapshots are JSON encoded, schema-versioned, capped at 48 KiB (leaving headroom below the database 64 KiB row-payload guard), and restored through Pydantic validation.
- Restore validates the requested run ID and organization against the snapshot, and fails closed if the latest checkpoint is corrupt, unsupported, or not committed. It never silently falls back to an older checkpoint. Save rejects stale or duplicate snapshot versions before appending.
- Checkpoint dictionaries reject common credential-bearing key names (password, secret, token, authorization, cookie, credential, API key).
- Added tests for round-trip restore, append index allocation, missing run/lease, rejected writes, oversized/secret payloads, corrupt latest checkpoint, stale versions, and tenant mismatch.
- RecoveryWorker can optionally restore the latest checkpoint while holding its run lease and pass it to a Harness-aware recovery handler. If a checkpoint exists but the handler cannot consume it, execution is deferred. If restore is corrupt or unavailable, execution is blocked and the lease is released.

## Existing database contract reused

The adapter only calls existing RPCs defined in tracked feature migrations:
- `get_agent_run_resume_state`
- `record_agent_run_step`

The run-step RPC requires an existing `agent_runs` row, and writes of succeeded/running/approval states require an active `agent_run_leases` row and matching fencing token. This adapter does not create runs or leases.

## Explicit limitations

- The adapter is not yet wired into the foreground AgentCore request path. RecoveryWorker can restore and hand the snapshot to an explicitly Harness-aware handler, but no production handler currently reconstructs the full plan and resumes the remaining AgentCore steps.
- The current application request path still lacks a verified, wired run-creation call that creates the `agent_runs` row before the API run. A read-only check of all available branches and Git history found none of the seven original baseline SQL files; the exact run table creation/status contract cannot be reconstructed safely.
- Added `resume_contract.py`: a bounded, versioned Agent resume envelope that stores the plan without copying tool definitions, plus only successful prior step results. Restore re-resolves tools against the current tenant/role-authorized catalog, verifies tool version/risk/input/output schemas, validates plan dependencies and bindings, binds the envelope/results to organization, actor and request IDs, and refuses approval-gated steps until the separate approval gate is satisfied. Sensitive fields and payloads above 40 KiB are rejected.
- The resume envelope is currently a source-level serialization/reconstruction contract. It is not yet written into Harness checkpoints by AgentCore, and no production recovery handler uses it to resume the remaining plan. Its dedicated tests are added but not verified passing because the latest GitHub Actions job reports a failed run with no step list or retrievable logs.
- Existing feature migrations are source-only. The canonical database migration gate remains blocked until all seven exact baseline SQL files are recovered and the complete chain is replayed and reviewed.
- No migration, database mutation, worker activation, merge, or deployment was performed.

## Next integration steps

1. Recover and verify the seven original baseline SQL sources.
2. Confirm the canonical `agent_runs` create/status/request-id contract and wire run creation before AgentCore dispatch.
3. Claim/heartbeat/release the existing run lease around the entire run lifecycle.
4. Embed the validated resume envelope in Harness checkpoints after each durable boundary, using the active lease token.
5. Implement a production Harness-aware recovery handler that restores the envelope and reconstructs the exact pending plan step without redispatching completed or ambiguous side effects.
6. Add API-level authenticated resume and worker integration tests against disposable PostgreSQL, then staging.


## Follow-up hardening — 2026-11-30

- RecoveryWorker now fails closed for every checkpoint-load exception, not only the adapter's typed error. It returns `blocked_checkpoint` and never invokes the legacy handler when checkpoint state could not be verified. `asyncio.CancelledError` is re-raised so shutdown/cancellation semantics remain intact; the existing lease-release `finally` still runs.
- Added regression coverage for unexpected store timeouts and cancellation, including the no-handler-call and lease-release assertions. Added a resume-contract case for normalized role names.
- Resume restoration now normalizes role names when matching the current tool catalog. Removed a duplicated request-scope guard found during source review.
- A source inspection of `/v1/agent/run` confirms it authenticates the user and constructs a trusted request context, but does not create an `agent_runs` row or acquire a run lease. AgentCore currently sets `HarnessSnapshot.run_id = context.request_id`; the persistence RPCs require an existing `agent_runs.id` and active lease. Therefore this request ID cannot safely be treated as a durable run ID. AgentCore checkpoint writes remain intentionally unwired.
- The tracked migrations inspected here alter/reference `public.agent_runs`, but do not establish its canonical creation schema or foreground run-creation contract. The missing baseline migration history remains a hard prerequisite. No migration or database action was performed.
- GitHub Actions continues to report failure with no job steps or retrievable logs. New regression tests are authored but not verified passing.

## Follow-up hardening — restored-plan validation parity — 2026-11-30

- Restore now revalidates the persisted plan shape instead of assuming it was produced by the current Planner: exact plan/step/binding fields, non-empty bounded goal/instructions/purpose, canonical step_N IDs, 1–12 steps, unique prior-step dependencies, and a final-only respond step.
- Tool steps require a current tenant/role-authorized tool ID and exact version, current risk level, schema-valid arguments, and an unchanged approval requirement. Respond steps must have no tool reference, arguments, bindings, or approval flag.
- Bindings are bounded and structurally validated; sources must be explicit dependencies on earlier tool steps, pointers are parsed, and target pointers must exist in the argument object. Duplicate binding targets are rejected.
- Added negative tests for malformed step IDs, duplicate and self-referential dependencies, blank/oversized plan text, malformed bindings, and invalid respond-step tool references.
- Source and test files were read back from GitHub after each sequential branch write. Automated tests have not been run or verified; the latest commit has not yet produced a confirmed passing Actions result.
- This remains a source-level contract hardening only. AgentCore does not yet persist this envelope into checkpoints, and the foreground run creation/lease lifecycle remains blocked on the missing canonical baseline SQL and verified agent_runs creation contract.

- CI evidence update: Actions run 46374253798 for the restored-plan hardening commit completed with failure. Its test job and immediate failed-job retry (attempt 2) both returned no step list and no retrievable log artifact (404). This does not establish whether the new tests or the runner failed; test status remains unverified.

## Follow-up hardening — checkpoint encoder/restore parity — 2026-11-30

- Checkpoint encoding now validates each successful tool result against the output schema of the exact planned tool step before serializing it. A checkpoint that would later fail restore validation is rejected at write time.
- Added a regression test for encoder rejection of a successful result that violates the tool output schema.
- Corrected an existing restore-scope test: it previously passed a mismatched request ID to the encoder, which already rejects it, so the test failed before reaching restore. It now encodes a valid result, mutates the persisted payload's request ID, and verifies that restore rejects it.
- Read-back of the updated source and test files was verified. The latest Python Quality run and its failed-job retry both ended in failure with empty step lists and no retrievable logs; automated test execution therefore remains unverified.
- No database or production lifecycle changes were made. Foreground run creation/lease acquisition remains blocked on the missing canonical baseline SQL.

## Follow-up hardening — checkpoint tool scope — 2026-11-30

- Encoder now rejects any planned tool that is disabled or explicitly scoped to a different organization before serializing checkpoint state. Organization-global tools remain eligible; restore still rechecks the current actor role and current catalog.
- Added regression coverage for disabled and cross-tenant tools.
- A pre-existing test setup defect was found and corrected: the restore request-scope test now mutates a valid serialized result rather than asking the encoder to create an invalid envelope. This ensures the assertion reaches the restore boundary.
- Current CI runs are consistently failing within seconds with a single check annotation, empty job step arrays, and no downloadable logs. The annotation endpoint is not exposed by the available repository read interface, so the exact runner failure cannot be established. No passing test result is claimed.

## Recovery edge-case correction — 2026-11-30

A source review found that a run containing only harness.checkpoint.v1 metadata rows could be classified as CONTINUE_AFTER_COMPLETED. That classification was unsafe because checkpoint rows are not executable plan steps and the current recovery coordinator cannot reconstruct the AgentCore plan from a Harness snapshot alone.

The coordinator now returns NO_STEPS when no executable run-step rows exist, with an explicit instruction to restore/reconstruct the executable plan before dispatch. A regression test covers multiple checkpoint-only rows. Existing raw step indices remain unchanged when executable rows and checkpoint metadata are interleaved.

This is a source-level correction only. Tests have been added but are not claimed as passing until a usable test run is observed.


## Follow-up — strict step-index typing (2026-11-30)

- Hardened the run-step persistence adapter and Harness checkpoint store to require exact integer step indexes. Python booleans are no longer accepted as integers (False == 0 and True == 1 would otherwise allow malformed JSON metadata to pass contiguous-index checks).
- The persistence adapter now rejects boolean/invalid indexes on both writes and resume-state reads; the Harness checkpoint store independently applies the same strict check before interpreting stored steps.
- Added regression tests for boolean indexes at both boundaries. Source and tests were read back from the branch; automated execution is not yet verified.

## Foreground run creation contract remains unresolved — 2026-11-30

- Re-inspected the current AgentCore entry path and tracked migration inventory. TrustedExecutionContext.request_id is a UUID, and AgentCore currently reuses it as HarnessSnapshot.run_id; however, this is only an in-memory identifier assignment.
- The foreground API does not create an agent_runs row or acquire a run lease before returning the Harness snapshot. The checkpoint adapter explicitly requires both an existing run row and an active lease.
- The tracked execution/recovery migrations alter or reference agent_runs, but none creates the base table. The migration reconciliation note confirms that the seven canonical baseline SQL source bodies are missing from this repository; the live history contains names/versions, not original SQL bodies.
- Consequently, no safe source-only adapter can infer the required agent_runs insert columns, defaults, status constraints, or request-id lifecycle from the available tracked source. Do not invent an insert, treat a request UUID as proof of a persisted run, or call checkpoint writes from AgentCore until the exact canonical contract is recovered.
- The existing run-step and lease RPCs remain usable only for already-created runs. This leaves Phase 143 partially implemented: checkpoint storage and recovery loading exist, but foreground creation, lease ownership, and production plan reconstruction/resume are not integrated.
- The external integration provider observer additionally now requires the returned execution ID to be an exact string match; a coercible numeric ID is rejected. Added a negative regression test. Source read-back is pending final verification and CI remains unverified.

- Baseline-source recovery search (2026-11-30): checked the repository default branch and all ten currently listed branches for the seven manifest migration filenames; none contains those SQL files. Queried GitHub commit history by each exact migration path; no prior commit was returned. This repository's visible branch/history set therefore does not provide an authoritative source to restore from. Continue to treat the missing baseline as a hard blocker; do not reconstruct from the live schema or from later migrations.


## Canonical Supabase read-only verification — 2026-11-30

The manifest identifies canonical project `xxcofgrqofonjqrckkze`; this exact reference was verified against the Supabase project metadata (name DANG, region eu-central-1, status ACTIVE_HEALTHY). Read-only live inspection confirmed the seven baseline migration versions listed in this report and the public `agent_runs` table. It did **not** find public `agent_run_steps` or `agent_run_leases` relations, nor public RPC functions matching `agent_run%`, `run_lease%`, or `run_step%`. The live `agent_runs.status` check currently allows queued/running/succeeded/blocked/failed/cancelled; it does not show the later feature status `awaiting_approval`.

This means the Phase 143 checkpoint adapter's required run-step and lease-fencing database contracts are not present in the canonical database at this inspection time. The later feature migrations that define those contracts remain unapplied according to the live migration ledger. The existing `agent_runs` table alone is insufficient to save or restore checkpoints. No DDL, data write, migration, or function execution was performed; only project metadata, migration inventory, table catalog, and PostgreSQL catalog SELECTs were read.


## Follow-up runtime and schema contract audit — 2026-11-30

Additional read-only inspection of canonical project `xxcofgrqofonjqrckkze` and current branch source found:

1. The live `public.agent_runs` table has primary key `(id)`, and unique key `(organization_id, request_id)`; it does **not** have a unique constraint on `(organization_id, id)`. The source migration `20261126240000_dang_atomic_run_leases.sql` declares `agent_run_leases_run_fk` referencing `agent_runs(organization_id, id)`. PostgreSQL requires a matching unique/primary key on the referenced column set. The migration therefore cannot be assumed applicable to the live schema as-is; this prerequisite must be resolved from canonical schema history and a disposable database replay before any deployment.
2. The live `agent_runs.status` CHECK currently permits only `queued`, `running`, `succeeded`, `blocked`, `failed`, and `cancelled`. It does not include the feature-level `awaiting_approval` value. The lease migration only claims queued/running runs, but any later transition/status contract must be reconciled with this live CHECK.
3. Current `AgentCore.handle` initializes Harness `run_id=context.request_id`. It does not create or load a corresponding `agent_runs` row, and does not invoke `SupabaseHarnessCheckpointStore.save`. The checkpoint adapter explicitly requires a pre-existing run row and active lease. Thus the current request ID is not yet a proven durable run identity, and AgentCore cannot persist its Harness state through the adapter.
4. `RecoveryWorker` can optionally load a checkpoint under a lease, but only delegates to a handler implementing `handle_with_harness`. The current `SupabaseRecoveryActionHandler` implements only `handle`, and its scope is verification of an already-running external execution; it does not reconstruct the saved `ExecutionPlan` or resume remaining AgentCore steps. No production Harness-aware recovery handler is configured by `runtime_factory.py`.
5. The existing `AgentResumeEnvelope` encoder/restore contract is a standalone module; current AgentCore and runtime factory do not call it. Full plan reconstruction and remaining-step execution therefore remain unintegrated.

These are source/runtime blockers, not just missing tests. No SQL, DDL, database rows, migrations, secrets, worker activation, or deployments were changed during this audit. Evidence came from PostgreSQL catalog SELECTs and read-only GitHub source inspection. Phase 143 remains blocked.


### Clarification to the composite-key prerequisite

The feature migration sequence was inspected further. `20261126180000_dang_tool_execution_persistence.sql` adds `UNIQUE (organization_id, id)` to `agent_runs` before creating `agent_run_steps`; this is the intended prerequisite for the later composite foreign keys in the run-step and lease migrations. Therefore the live catalog finding above does **not** by itself prove that the ordered feature migration chain is invalid. It proves only that the prerequisite is not yet present in the canonical live database because the feature migration set is unapplied. The required validation remains a complete ordered replay from the exact seven baseline migrations on a disposable database, including this prerequisite and all later migrations. The live `agent_runs.status` CHECK still lacks `awaiting_approval`; this must be checked against the complete migration chain before relying on any run-level status transition. No database changes were made.


## CI migration-coverage correction — 2026-11-30

A workflow audit found that `.github/workflows/python-quality.yml` applied `20261126230000_dang_run_step_recovery.sql` and then the run-lease migration, but omitted `20261126233000_dang_run_step_workflow_reference.sql`. That omitted migration adds `execution_target_ref` and replaces the run-step RPC signature used by the current recovery/checkpoint adapter. The Python Quality workflow now applies this migration in timestamp order between the run-step recovery and atomic run-lease migrations. The workflow file was read back after the branch write.

The resulting commit's Python Quality run still completed as failure in approximately three seconds; GitHub returned `steps: null` and `logs_url: null`. A retry of the previous failed job also completed as failure without logs. Therefore this workflow edit is source-verified but its SQL replay and Python tests remain unverified. No production migration or database change was performed.


## Run-step lease takeover correction — 2026-11-30

- The SQL integration test still called `record_agent_run_step` with the pre-`execution_target_ref` positional signature after the workflow-reference migration replaced that RPC signature. Updated every call in `supabase/tests/run_step_lease_fencing.sql` to pass the explicit nullable workflow ID.
- The same test exposed a second contract defect: the workflow-reference RPC's upsert predicate required the incoming lease token to equal the row's previous lease token. That prevented a newly claimed, valid lease owner from taking over an unfinished step after the previous lease expired.
- Added `20261130110000_dang_run_step_lease_takeover.sql` to remove that stale-token equality predicate. The incoming token is now validated by the database trigger against the currently active lease. A stale token still fails at the trigger; a current token can take over an unfinished step. Succeeded steps remain immutable through the existing upsert predicate.
- Updated Python Quality CI to apply the additive migration after the run-step lease-fencing migration and before `run_step_lease_fencing.sql`.
- Migration, workflow, and SQL test files were read back from the working branch after writes. No PostgreSQL test execution or passing CI result has yet been observed. No live database migration, worker activation, merge, or deployment was performed.


## CI diagnostic follow-up — 2026-11-30

- The baseline migration checker was configured with `--strict` under `if: always()`. Since the seven authoritative baseline SQL bodies remain absent, that step necessarily returned non-zero on every run, independently of feature-test outcomes. The workflow now runs the checker in its default reporting mode so it records the missing-source blocker without masking the test suite result. The strict command remains a required release/deployment gate; this is not permission to migrate the canonical database.
- The disposable PostgreSQL bootstrap created the `extensions` schema and pgvector extension but did not install pgcrypto. The run-step RPCs call `extensions.digest(...)`; added `CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA extensions` before granting extension-schema function privileges.
- Both changes were read back from the working branch. The resulting Python Quality run (#2231) still failed in approximately three seconds with no reported job steps or downloadable logs. Consequently, it is not possible to attribute that run to SQL, Python, the runner, or another setup failure. No successful test run has been verified.
- Phase 143 remains blocked on durable AgentCore run identity/creation, lease acquisition and checkpoint wiring, a production Harness-aware recovery handler, full resume-envelope integration, exact baseline source recovery, and a successful disposable PostgreSQL replay plus test run.


## Checkpoint SQL round-trip coverage — 2026-11-30

- Extended `supabase/tests/run_step_lease_fencing.sql` to persist a versioned `harness.checkpoint.v1` metadata row using the active worker lease, then read it back through `get_agent_run_resume_state` and assert run identity, tenant identity, checkpoint schema version, and checkpoint payload content.
- The same disposable SQL test then expires the first lease, confirms the old fencing token cannot update the unfinished tool step, and confirms the newly claimed lease can take over that step. This now covers checkpoint RPC round-trip and lease takeover in one transaction-scoped test fixture.
- The SQL test file was read back after the write. Python Quality run #2235 still failed before reporting any job steps (`steps: null`, `logs_url: null`); its log endpoint was unavailable (404). Thus this test has not executed in CI and is not marked passed.
- Local PostgreSQL tooling was not available in the execution environment, so no local SQL replay is claimed. Next verification requires a functioning disposable PostgreSQL CI runner or an equivalent local PostgreSQL environment.

## Runner-assignment diagnostics — 2026-11-30

- Inspected GitHub Actions run #2235 (run ID `46383336380`) and the subsequent latest-head run #2237 (run ID `46383387481`) through the GitHub REST run/job metadata.
- Both jobs completed as failure in approximately one second after their recorded start. Both report `runner_id: 0`, an empty `runner_name`, the requested label `ubuntu-latest`, and an empty `steps` array. The run/job records therefore establish that no GitHub-hosted runner was assigned and no workflow step began; they do not establish why runner assignment failed.
- Run #2237 is attached to current branch head `8813b6582df044a167df8cd54965c3123f95b218`. The current GitHub Status page reports all systems operational and no incident on November 30, 2026; this does not retroactively identify the cause of these individual job failures.
- Do not modify application code or workflow syntax to compensate for an unassigned runner without further evidence. Python tests, lint, migration replay, and SQL integration tests remain unexecuted/unverified for these runs. Retry only after confirming runner assignment is functioning; preserve the current branch and PR state.
- No workflow rerun, repository setting change, migration, database mutation, merge, or deployment was performed during this diagnostic.
