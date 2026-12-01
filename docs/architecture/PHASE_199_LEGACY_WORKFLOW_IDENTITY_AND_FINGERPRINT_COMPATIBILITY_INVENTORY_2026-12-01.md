# Phase 199 — Legacy Workflow Identity and Fingerprint Compatibility Inventory

Date: 2026-12-01  
Audited PR head: `a913c6282e4f75ff72af8cb390026dbfd1ac8914`  
Scope: read-only source, tests, and feature-migration audit. No application, SQL, database, CI, or deployment changes are authorized by this phase.

## 1. Executive result

The n8n adapter, observer, n8n documentation, and n8n-specific tests remain deleted from the PR head (per Phase 198). The current provider enum is limited to `local`, `api`, and `mcp`. The remaining `workflow_id` references are not evidence of a live n8n execution provider, but they are embedded in persisted operation identity, old payload parsing, approval bindings, run-step RPC arguments, tests, and historical schema compatibility.

**Removal is not safe yet.** The current dispatcher emits operation payload contract `1.2`, includes `workflow_id` (including explicit null) in the tool identity object, and hashes that payload for durable idempotency. The operation handler accepts `1.0`, `1.1`, and `1.2` with different exact key sets. The handler also revalidates the stored provider/workflow identity against the tenant-scoped registry. The synchronous dispatcher separately includes workflow identity in its own SHA-256 fingerprint and approval check.

No fingerprint, payload, approval, RPC, SQL, or database contract was changed in this phase.

## 2. Field-by-field inventory

| Field / identifier | Source of truth / current use | Compatibility significance |
|---|---|---|
| `ToolDefinition.workflow_id` | `contracts.py`, optional string (max 128) | Legacy identity slot; removing it changes Pydantic model shape and all callers/tests. |
| `tool.workflow_id` in durable payload | `dispatcher.py`, emitted under `tool` with contract `1.2` | Included in canonical operation fingerprint payload. Null is still a serialized JSON value and therefore fingerprint-significant. |
| `tool.workflow_id` in synchronous payload | `dispatcher.py`, second dispatch path | Included in the synchronous SHA-256 canonical JSON before execution/idempotency checks. |
| `workflow_id` in approval fingerprint | `dispatcher.py`, approval-required path | Included in the SHA-256 JSON object used to bind approval to tool identity, organization, actor, arguments, and idempotency key. |
| `workflow_id` in approval execution snapshot | Approval snapshot schema currently contains tool ID/version, arguments, idempotency key, original request, organization, actor; it does not explicitly store workflow_id in the visible snapshot object | Approval fingerprint still indirectly binds the field; changing it can invalidate old approval verification even though the snapshot's visible key set does not include it. |
| `workflow_id` in handler parser | `operation_handler.py`, exact accepted tool key sets for contracts `1.1` and `1.2` | Old payloads must retain their exact historical parser and identity checks. |
| Registry comparison | Handler compares persisted provider and workflow ID with the freshly loaded tenant-scoped tool; provider/target are also revalidated | Do not weaken tenant/tool revalidation while removing legacy identity. |
| `p_workflow_id` | `supabase_execution_persistence.py::record_run_step` passes optional workflow_id to `record_agent_run_step` | RPC signature and deployed function/table dependency are not proven by this source-only phase. |
| `workflow_execution_id` | Result field / provider execution identifier; handler returns it in an `unknown_outcome` result envelope | Name is legacy-shaped but is an execution receipt, not the configured workflow identity. Do not remove/rename as part of workflow_id cleanup without a separate result-contract migration. |
| `n8n_workflow_id` | Legacy `workflow_registry` schema reference from earlier audit | Historical database column. Its absence/population cannot be inferred from current source or a zero-row bounded query on another table. |

## 3. Payload-version compatibility

The durable operation handler's parser currently supports three distinct contracts:

- `1.0`: tool object contains exactly `tool_id` and `version`.
- `1.1`: tool object contains exactly `tool_id`, `version`, `execution_provider`, and `workflow_id`.
- `1.2`: adds `execution_target_ref` to the `1.1` identity envelope.

The top-level operation envelope is closed: `contract_version`, `request_id`, `trace_id`, `tool`, `input`, and `execution`. Unknown/missing keys are rejected. The parser validates provider values against `local`, `api`, and `mcp`, validates target requirements for API/MCP, validates idempotency key bounds, and then the handler re-loads the tenant-scoped tool definition and compares the stored identity before dispatch.

The current durable dispatcher emits `1.2`; the legacy parser branches are still necessary for already-persisted records until their terminal/reconciliation state is established. Do not change the current emitter or parser key sets as an isolated cleanup.

## 4. Fingerprint and approval compatibility

Three related but distinct mechanisms were observed:

1. **Durable operation fingerprint:** `canonical_operation_fingerprint(..., version=1)` serializes fingerprint version, organization, actor, operation type, and payload using sorted compact JSON, UTF-8, `ensure_ascii=False`, and `allow_nan=False`, then SHA-256. The dispatcher excludes only top-level request_id and trace_id from the payload before hashing. The payload still includes contract_version, tool identity (including workflow_id), input, idempotency key, and approval ID. The ledger persists `request_fingerprint_version=1` separately from the digest.
2. **Approval fingerprint:** the dispatcher independently hashes sorted compact JSON containing tool ID/version, provider, workflow_id, optional target reference, organization, actor, arguments, and idempotency key. This is a separate digest path; it is not the same function or version envelope as the durable operation fingerprint.
3. **Synchronous idempotency fingerprint:** the non-durable dispatch path independently builds sorted compact JSON with tool identity, organization, actor, arguments, and idempotency key, then hashes it with SHA-256. The approval validation path in that branch uses this fingerprint.

Consequences:
- Removing a nullable `workflow_id` key, changing null to omission, changing contract_version, or changing the canonical JSON shape changes one or more digests.
- The durable operation fingerprint version and operation payload contract version are separate version axes; they must not be conflated.
- Approval snapshot equality is exact dictionary equality. Its current visible keys are tool_id, tool_version, arguments, idempotency_key, original_request_id, organization_id, and actor_user_id. Approval fingerprint still binds workflow identity separately.
- Never recompute historical fingerprints using the new algorithm during replay. Preserve the exact old verification path for each stored version until the record is terminal and reconciled.

## 5. Tests found

At the audited head:
- `tests/test_operation_handler.py` contains contract `1.1` payloads with non-null workflow IDs, registry-mismatch coverage, contract `1.2` payloads with null workflow IDs, and assertions around provider execution IDs.
- `tests/test_tool_dispatcher.py` asserts that emitted contract `1.2` contains `workflow_id` (including null) and includes workflow identity in expected canonical fingerprint construction.
- `tests/test_supabase_execution_persistence.py` covers durable run request fingerprint validation and RPC payloads; the run-step workflow argument must be inspected in its focused test block before any RPC signature change.
- The test inventory demonstrates intentional compatibility coverage; it does not establish that production rows are empty or that the legacy RPC can be removed.

## 6. Migration / RPC boundary

The four durable-run feature migrations audited at this head are:
- `20261130120000_dang_durable_run_identity.sql`
- `20261130130000_dang_durable_run_terminal_lifecycle.sql`
- `20261130140000_dang_durable_run_atomic_suspension.sql`
- `20261130150000_dang_durable_run_atomic_resume.sql`

They define durable-run identity/fingerprints, terminal lifecycle, atomic suspension/checkpoints, and atomic non-approval resume. They do not establish the historical baseline schema or prove the deployed `record_agent_run_step` RPC signature. The run-step RPC call still sends `p_workflow_id`; the SQL function definition and backing column must be located in the recovered baseline/migration history before changing that argument.

The seven historical baseline SQL files remain a critical source-recovery blocker (see Phase 184). This phase did not reconstruct, replace, or infer them. No canonical database query or mutation was performed.

## 7. Required safe migration design (not implementation)

1. Recover all seven exact historical baseline SQL files byte-for-byte from a trusted workspace or backup and verify provenance. Do not reconstruct from schema snapshots.
2. Inventory all persisted operation rows by operation type, payload contract version, request fingerprint version, and workflow identity null/non-null status using bounded read-only queries. Inventory approval records/snapshots and run-step rows separately. Preserve tenant scoping and do not expose sensitive payload contents.
3. Inventory the actual deployed RPC signature, function body, table columns, indexes, policies, grants, and migration history for `record_agent_run_step` and `workflow_registry`.
4. Define a new operation payload contract version that omits legacy workflow identity only for newly created records. Keep parsers for `1.0`, `1.1`, and `1.2` unchanged for replay/verification.
5. Define explicit fingerprint version dispatch. Old operation and approval fingerprints must be verified with their exact historical canonicalization; new records use a new version. Never silently normalize null to absent or re-hash old payloads.
6. Keep registry revalidation, tenant scoping, approval snapshot exact equality, idempotency conflict behavior, fencing, and unknown-outcome handling intact.
7. Only after full baseline recovery, disposable PostgreSQL 17 migration replay, and compatibility tests may a separately reviewed migration remove database columns/RPC arguments. Canonical migration remains separately gated and is not authorized here.

Required regression tests before implementation approval:
- Replay fixtures for operation payload contracts 1.0, 1.1, and 1.2.
- Same idempotency key with old/new fingerprint versions: deterministic replay or conflict, never accidental re-execution.
- Null-vs-omitted workflow identity fingerprint distinction.
- Approval snapshot exact equality and legacy approval fingerprint verification.
- Tenant-scoped registry mutation/replacement rejection.
- Run-step RPC old signature compatibility and new signature contract on disposable PostgreSQL 17.
- Unknown external outcome, retry, and duplicate side-effect protections.
- Terminal/reconciled record gate before dropping legacy fields.

## 8. Separate CI finding — Squid runtime

For commit `a913c6282e4f75ff72af8cb390026dbfd1ac8914`:
- Python Quality #3902: success.
- Durable Run PostgreSQL Contract #244: success.
- Squid Egress Proxy Runtime #1362: failure before the Squid config/proxy probes ran.

The failure occurred in the runner's `apt-get install squid curl` step: Ubuntu package retrieval for `squid-langpack_20220130-1_all.deb` returned HTTP 503 from the configured security mirror. The job exited 100; the shell syntax and live proxy security probe steps were skipped. This is an environment/package-mirror failure, not a failed Squid policy assertion. It is also not a passing runtime attestation. Do not manually rerun under the current CI quota; address package installation reliability in a later controlled change and then rerun the same runtime probes.

## 9. Explicit non-actions and gate

- No source code or SQL changed.
- No migration was executed.
- No canonical Supabase read/write was performed.
- No secrets, environment variables, Render settings, Redis, worker activation, merge, or deploy changed.
- n8n adapters/docs/tests were not restored.
- PR #7 must remain open, Draft, unmerged, and targeted at `feature/dang-core-google-audio-integration`.

**Phase 199 result: source/test compatibility inventory and migration design documented; legacy removal remains blocked.** The next permissible step is to continue read-only repository inspection and baseline-source recovery. Do not implement field removal until the baseline and canonical data/RPC inventory gates are satisfied.
