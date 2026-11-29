# Phase 26 — Release Order and Final Execution Contract Reconciliation
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only reconciliation of the full execution migration source order, current Python persistence adapter contracts, SQL test references, and the previous Phase 23/24 audit notes. No code, SQL, database, workflow, CI, deployment, or production state was changed in this phase. Two prior audit documents were corrected where a source-level claim was disproven by the actual migration file.

## 1. Verified full execution migration order
1. `20261126180000_dang_tool_execution_persistence.sql` — composite run key, approval_requests, agent_run_steps, execution_idempotency, initial RPCs/RLS.
2. `20261126183000_dang_approval_request_creation.sql` — pending approval uniqueness and initial seven-argument create RPC.
3. `20261126190000_dang_approval_decisions.sql` — authenticated JWT-derived approver decision, role check, self-approval denial, expiry.
4. `20261126200000_dang_approval_inbox.sql` — authenticated tenant-scoped approval inbox.
5. `20261126210000_dang_private_approval_execution_payloads.sql` — service-only immutable execution snapshot table and eight-argument create RPC; replaces seven-argument RPC.
6. `20261126220000_dang_idempotency_lease_fencing.sql` — lease token on idempotency rows, token rotation on reclaim, six-argument terminal completion RPC.
7. `20261126230000_dang_run_step_recovery.sql` — run-step snapshots and 12-argument record RPC.
8. `20261126233000_dang_run_step_workflow_reference.sql` — explicitly drops the old 12-argument record RPC and creates the 13-argument workflow-aware RPC expected by Python.
9. `20261126240000_dang_atomic_run_leases.sql` — atomic run lease table and claim/renew/release RPCs, initial lease trigger.
10. `20261126250000_dang_recovery_candidate_source.sql` — service-only recovery candidate discovery.
11. `20261128180000_dang_run_step_update_lease_fencing.sql` — tightens the trigger so every update requires an active fencing token, including transitions back to pending.

## 2. Important correction to earlier audit
The prior Phase 23 and Phase 24 documents incorrectly stated that the 12-argument `record_agent_run_step` function remained after the workflow-reference migration. Source inspection confirms migration 20261126233000 explicitly drops the 12-argument signature before creating the 13-argument function. Both earlier documents have now been corrected. No redundant cleanup migration should be created for this issue.

## 3. Confirmed CI coverage mismatch
The Python Quality workflow currently applies only execution migrations 20261126180000, 20261126230000, 20261126240000, and 20261128180000. It skips 20261126183000, 20261126190000, 20261126200000, 20261126210000, 20261126220000, 20261126233000, and 20261126250000.
The current SQL test calls the 12-argument run-step function. It therefore does not validate the final 13-argument adapter contract, lease-token idempotency RPC, approval snapshot flow, authenticated inbox/decision, or recovery candidate source.
The Python adapter's final contracts are: `reserve_execution_idempotency` returns a fencing token; `complete_execution_idempotency` takes the fencing token; `record_agent_run_step` accepts `p_workflow_id`. These require migrations 20261126220000 and 20261126233000, which CI currently omits.

## 4. Approval RLS finding
The initial approval SELECT policy allows `requester_id = auth.uid()` without also requiring current active organization membership. The manager branch uses `private.has_org_role`. This may allow a former/suspended member to continue reading their own approval metadata after removal from an organization. Propose a forward-only policy change requiring active membership for requester self-read, while preserving the manager role path. First confirm the exact canonical `private.is_org_member` semantics and test membership revocation. Do not edit the historical migration.

## 5. Idempotency namespace behavior
The dispatcher fingerprint binds tool ID, tool version, organization ID, authenticated actor ID, and arguments. The SQL unique key is `(organization_id, idempotency_key)`. This means two different actors in the same organization who reuse the same idempotency key collide at the organization namespace; the different actor-bound fingerprint causes a conflict. This is fail-closed and prevents cross-actor replay, but it is not actor-isolated key space. Preserve this behavior until the product explicitly chooses organization-wide or actor-scoped idempotency.

## 6. Approval snapshot binding needs an explicit decision
The dispatcher fingerprint does not include `idempotency_key`, while the persisted execution snapshot does include it. The pending-approval unique key uses organization, request ID, tool, version, and payload fingerprint. If the same requester/request/tool/arguments are submitted again with a different idempotency key while the same approval is pending, the pending row may be reused and the service-only snapshot upsert may replace the stored idempotency key. The original-key continuation will then fail the exact snapshot comparison while the newer-key continuation may pass. This remains fail-closed, but the intended UX and deduplication semantics should be decided and covered by tests. Options to evaluate: include idempotency key in the approval fingerprint/action identity, or explicitly treat one pending approval as a shared action whose latest execution key is authoritative. Do not change behavior without that decision.

## 7. Historical baseline provenance blocker remains
The canonical Supabase project `xxcofgrqofonjqrckkze` is healthy and its live migration ledger matches the seven-entry baseline manifest. The exact seven baseline SQL files were not found in any of the 12 inspected Git branches, and GitHub path history for those exact paths returned no commits. The canonical Supabase project has no development branches. Do not reconstruct these historical files from the live schema or synthesize replacements.

## 8. Required priority order
1. Recover and checksum the exact seven baseline SQL artifacts from the original Supabase migration source, a verified backup, or the original trusted deployment artifact. If impossible, design a transparent baseline-attestation process that does not pretend the missing SQL was replayed.
2. Obtain an isolated disposable PostgreSQL/Supabase environment. The current tool runtime has no local psql/PostgreSQL/Docker; GitHub Actions currently stops at the deterministic strict baseline gate and earlier runner failures had no visible test steps.
3. Replay the seven verified baseline migrations (or the explicitly attested fixture) followed by all ten execution migrations and the 20261128180000 lease-fencing migration in order.
4. Assert final RPC identities and grants, including only the 13-argument run-step API and six-argument idempotency completion API.
5. Add SQL integration tests for approval membership revocation, inbox and self-approval, exact snapshot continuation, idempotency actor/key semantics, concurrent reservations, lease reclaim/fencing, and recovery candidate scoping.
6. Update CI to exercise the full ordered migration chain only after the baseline provenance approach is approved; retain a red release gate until the canonical baseline is reproducible.
7. Only after isolated replay and positive tests pass, prepare a canonical migration plan for explicit approval. Do not merge, activate n8n, or deploy as part of this phase.

## Evidence limits
This phase reconciles source code and pipeline declarations only. It does not claim successful SQL replay, successful CI, live approval persistence, or positive production tool execution.