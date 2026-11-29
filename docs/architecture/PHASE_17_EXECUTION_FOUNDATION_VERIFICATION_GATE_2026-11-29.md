# Phase 17 — Execution Foundation Verification Gate
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29
Reviewed head: 5d34c24b6a32ecbc9dae1e817730fa6ccbb8961a

## Purpose
Keep implementation in dependency order. Do not start generic API execution, MCP runtime, connector lifecycle schema, vendor templates, Multi-Agent, or API management until the existing Agent Core → Supabase registry → ToolDispatcher → n8n execution path has passed source, automated-test, and disposable-environment gates.

## Current source state
- The repository already contains a single Agent Core composition with tenant-scoped Supabase tool/workflow registry, GuardrailEngine, ToolDispatcher, durable Supabase execution persistence, approval snapshot checks, and an n8n executor adapter.
- The Phase 12 change is present in the integration branch: ToolDefinition carries the existing registry row UUID; SupabaseToolRegistry maps it; ToolDispatcher constructs the authenticated actor and trusted registry-resolution envelope expected by the draft n8n Tool Execution Gateway. This uses the existing registry schema; no migration is needed for this mapping.
- The dispatcher still relies on the service-to-service n8n Header Auth boundary. The actor verification marker is constructed by FastAPI and is not a cryptographic proof. n8n must not treat a client-supplied marker as trusted.
- The canonical public ingress path through Cloudflare and the internal FastAPI-to-n8n path remain distinct. Do not merge their identity or proof contracts.
- The live tool_registry and workflow_registry were previously inspected as empty. A positive business-tool dispatch cannot be tested against the live canonical project without adding approved disposable records; do not create those records in production.

## Latest CI evidence
At reviewed head 5d34c24b6a32ecbc9dae1e817730fa6ccbb8961a:
- Python Quality run 46252507156 concluded failure.
- Its only job was test, completed approximately two seconds after creation.
- GitHub reports runner_id: 0, empty runner_name, and steps: [].
- The Google Play RTDN Ordering SQL run at the same head also failed at the same pre-step stage.
- This is evidence that the runner/job did not reach any workflow step. It is not evidence that pytest, Ruff, SQL tests, or application code failed. The underlying GitHub Actions scheduling/account limitation is not proven from this data.

## Verification gate
| Check | Evidence | Status |
|---|---|---|
| Source contract mapping | Current branch source and tests inspected | Present; not executed here |
| Python tests | No runner steps in latest CI job | Blocked / unverified |
| Ruff | No runner steps in latest CI job | Blocked / unverified |
| Disposable PostgreSQL migration suite | No runner steps in latest CI job | Blocked / unverified |
| n8n Header Auth header-name alignment | Credential metadata does not expose configured header name | Unverified |
| Non-side-effecting positive n8n contract test | No disposable tenant/tool rows and no approved test identity | Blocked |
| Production or canonical DB mutation | None performed | Preserved |

## Ordered next actions
1. Restore an observable test execution environment without changing application code or consuming repeated hosted-runner attempts blindly. Use an approved local/alternative runner or obtain the exact GitHub Actions account/runner failure details.
2. Run focused Python tests for tool contracts, Supabase registry mapping, dispatcher, approval creation, durable idempotency, and n8n dispatcher integration; then run the full suite and Ruff.
3. Execute disposable PostgreSQL migration/SQL tests against an isolated database, never the canonical Supabase project.
4. Inspect only non-secret Header Auth metadata in n8n and confirm the configured header name matches the FastAPI adapter. Never read or expose credential values.
5. Provision a disposable tenant, registry tool/workflow rows, and a side-effect-free mock/test workflow in an isolated environment; run the signed/authenticated positive contract path and verify tenant, actor, registry UUID, tool version, idempotency, approval, and audit behavior.
6. Only after all gates pass, mark the execution foundation ready and begin the versioned universal connector manifest contract.

## Explicit non-actions
No n8n workflow was activated, published, or executed. No Supabase migration, row, policy, or secret was changed. No Cloudflare Worker was deployed. No PR was merged. No production service was modified.

## Gate decision
**NOT PASSED.** Continue with verification and environment repair only. Do not start the MCP/API connector runtime yet; doing so would place a new integration surface on top of an unverified execution boundary.

## Follow-up verification — n8n credential contract
A read-only full-detail inspection of draft workflow `WdeE1qxaue8yoHeR` confirmed:
- The webhook node uses Header Auth credential ID `C5EYoCkLZMfhqbqD` (`Header Auth account`).
- n8n trigger metadata explicitly states the required header name is `X-DANG-Gateway-Key`, matching the FastAPI adapter contract. The credential secret value was not read.
- The webhook path is `dang-tool-execute`; workflow remains inactive and unpublished, with zero triggers in its publication state.
- The workflow validator expects `input` and `execution.idempotency_key`; the current ToolDispatcher payload sends both fields. The current payload also sends `actor`, `tool`, and `registry_resolution` fields checked by the validator.

This closes the previous header-name alignment uncertainty and confirms structural field-name alignment between the inspected current dispatcher payload and the draft validator. It does not prove a successful webhook execution, credential value validity, child workflow correctness, tenant runtime authorization, or production readiness. No workflow was executed or modified.


## Controlled retry — latest CI attempt
On 2026-11-29, retried only the failed jobs for the existing Python Quality run `46253133208` and RTDN Ordering SQL run `46253133136` (no new workflow run and no source changes). Both retry attempts again completed as failures before exposing executable steps:
- Python Quality retry job `141316079499`: completed/failure; GitHub job summary returned no step list.
- RTDN SQL retry job `141316084808`: completed/failure; GitHub job summary returned no step list.
- Attempted to retrieve the Python retry job logs; GitHub returned 404 `BlobNotFound`, so no runner diagnostic log was available. The RTDN log retrieval was not used to infer a cause.

This confirms that a controlled retry did not restore observable test execution. It still does not identify the root cause or establish any application test failure. Do not edit application code or loosen CI gates based on this evidence. Next action requires repository Actions/runner availability to be restored or an isolated alternate runner supplied; then run the existing workflow commands unchanged.
