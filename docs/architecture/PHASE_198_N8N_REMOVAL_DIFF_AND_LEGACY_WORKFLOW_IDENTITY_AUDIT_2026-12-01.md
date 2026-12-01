# Phase 198 — n8n Removal Diff and Legacy Workflow Identity Audit

Date: 2026-12-01
Audited PR: #7
Base: `feature/dang-core-google-audio-integration`
Audited head: `725fe8cdda79b4d6fd01ecb5871ec93ee87f3ae7`
Scope: compare the PR base to its exact head, inspect deletion patches for n8n implementation/docs/tests, and inspect remaining Python workflow identity references. Read-only audit; no runtime or database changes.

## Executive result

The current PR head has already removed the n8n adapter, execution observer, integration documentation, architecture notes, and n8n-specific tests from the proposed tree. This is stronger than the Phase 197 wording suggested.

However, the provider-neutral tool and execution contracts still carry legacy `workflow_id` fields and include them in durable operation payload validation and approval/idempotency fingerprint material. The Supabase execution persistence adapter still accepts and forwards `workflow_id` as `p_workflow_id` to the legacy run-step RPC. These references are not proof that n8n is still executable, but they are compatibility residue and must not be deleted casually.

The correct next step is not to restore n8n or to perform a blind global string replacement. It is to define and test a versioned compatibility boundary for old persisted payloads and approval snapshots before removing the legacy field from current contracts.

## 1. Exact PR diff evidence

The GitHub compare endpoint for the exact base/head reports these n8n-related paths as `removed`:

- `apps/api/src/dang/tools/adapters/n8n.py` — 174 lines deleted.
- `apps/api/src/dang/tools/adapters/n8n_observer.py` — 202 lines deleted.
- `docs/architecture/PHASE_121_N8N_DECOUPLING_AUDIT_AND_SAFE_PLAN_2026-11-29.md` — 86 lines deleted.
- `docs/architecture/PHASE_137_N8N_OPTIONAL_PROVIDER_RUNTIME_2026-11-30.md` — 68 lines deleted.
- `docs/architecture/n8n-execution-observer.md` — 22 lines deleted.
- `docs/integrations/n8n.md` — 47 lines deleted.
- `tests/test_n8n_adapter.py` — 203 lines deleted.
- `tests/test_n8n_dispatcher_integration.py` — 101 lines deleted.
- `tests/test_n8n_execution_observer.py` — 302 lines deleted.

The current head returns 404 for these removed paths, consistent with the deletion diff. The earlier Phase 197 sentence saying those n8n implementation/docs/tests still remain in the current source tree was imprecise; this phase corrects that interpretation. The PR changed-file inventory includes deleted paths because it describes the diff, not only files present at head.

## 2. Remaining compatibility references verified at head

### Tool definition contract

`apps/api/src/dang/tools/contracts.py` still declares:
- `execution_provider: Literal["local", "api", "mcp"]`
- `execution_target_ref`
- `workflow_id: str | None`

The provider enum is already Python-native (local/API/MCP); n8n is not an allowed current provider value. The optional workflow identifier is nevertheless still present in the model.

### Dispatcher and fingerprints

`apps/api/src/dang/tools/dispatcher.py` still includes `execution_provider`, `workflow_id`, and `execution_target_ref` in operation payload construction and approval/fingerprint material. The durable dispatch path and synchronous dispatch path both contain legacy workflow identity references.

Removing or changing this field can alter canonical fingerprints. A payload that was previously approved or accepted may then fail equality checks or replay as a different operation. Compatibility must be versioned and regression-tested.

### Durable operation handler

`apps/api/src/dang/tools/operation_handler.py` still:
- requires/validates the legacy `workflow_id` key in the persisted tool identity envelope,
- reloads the current tenant-scoped tool definition,
- compares the stored workflow identifier with the current registry value,
- passes the value into the dispatch request.

The current Supabase registry constructs tools with `workflow_id=None`, while provider selection is limited to `local`, `api`, and `mcp`. This indicates a legacy identity slot, not a live n8n adapter.

### Run-step persistence

`apps/api/src/dang/tools/supabase_execution_persistence.py` still accepts an optional `workflow_id` in run-step persistence and forwards it to the RPC parameter `p_workflow_id`. The current PR includes a test asserting this behavior.

This RPC parameter and any corresponding database column/function contract are separate from the removed n8n HTTP adapter. Their deployed canonical presence has not been established by this phase.

### Database residue

Earlier read-only canonical schema audits found `workflow_registry.n8n_workflow_id` in the legacy schema and no populated registry rows in the bounded query. Phase 198 does not re-query the database and does not claim that all historical records are absent. No database changes were made.

## 3. Safe removal sequence

1. Preserve the current head's deletion of n8n adapter, observer, docs, and tests. Do not reintroduce n8n as an optional provider.
2. Inventory every remaining `workflow_id` read/write, payload version, persisted operation, approval snapshot, run-step RPC, SQL function, table column, and migration history.
3. Establish whether any non-null workflow references or old contract-version payloads exist in canonical data. Use bounded read-only queries after the historical migration baseline has been recovered; do not infer absence from an empty registry table alone.
4. Define a new versioned operation/approval fingerprint contract. Keep legacy verification for old records until they are terminal and reconciled; do not silently recompute old fingerprints.
5. Update the tool model, dispatcher, operation handler, run-step persistence, RPC/function contract, and tests in one compatibility-reviewed sequence.
6. Add regression tests for replay of legacy payloads, approval snapshot equality, idempotency conflicts, unknown outcomes, and tenant-scoped tool revalidation.
7. Only after disposable PostgreSQL 17 migration replay and application tests pass, consider a separately approved canonical migration. No production migration is authorized by this audit.

## 4. Phase 198 findings and gates

| Area | Finding | Status |
|---|---|---|
| n8n execution adapter | Deleted from PR head | Removed in proposed tree |
| n8n execution observer | Deleted from PR head | Removed in proposed tree |
| n8n-specific docs/tests | Deleted from PR head | Removed in proposed tree |
| Current provider enum | local/API/MCP only | Python-native |
| Legacy workflow_id model field | Still present | Compatibility residue |
| Dispatcher/fingerprint references | Still present | Must be versioned before removal |
| Durable handler workflow comparison | Still present | Must preserve old payload safety |
| Supabase run-step p_workflow_id | Still present in adapter | DB contract not verified here |
| Canonical n8n data absence | Not established by this phase | Requires read-only DB inventory after baseline recovery |
| n8n/low-code runtime activation | No evidence found in this audit | Not activated |

## 5. CI and safety boundary

For the audited head `725fe8cdda79b4d6fd01ecb5871ec93ee87f3ae7`, GitHub Actions reported:
- Python Quality #3900 — success.
- Durable Run PostgreSQL Contract #243 — success.
- Squid Egress Proxy Runtime #1360 — success.

These are CI results for this exact commit only. They do not prove canonical migration deployment, production worker activation, or absence of legacy persisted workflow identifiers.

This phase is documentation-only. No application source, tests, SQL, migration, database row, RLS policy, grant, secret, environment setting, Render service, Redis service, production process, merge, or deployment was changed or activated.

## Next gate

Phase 199 should produce a field-by-field compatibility inventory and a versioned legacy payload/fingerprint migration design. Implementation must remain blocked until the seven exact historical baseline SQL files are recovered byte-for-byte and the canonical schema/data inventory can be safely verified.
