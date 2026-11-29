# DANG — Targeted Defect Fixes and Verification Log

**Date:** 2026-11-29  
**Branch:** `integration/dang-backend-safe-consolidation-2026-11-29`  
**Head at record time:** `35fb8fc4d2dde95a8e6296a5be7b91d47d0c5335`  
**Parent review baseline:** `9b90671188fece215abb8c92166a14444f1f3435`

## Preservation boundary

All work in this change set is limited to the integration branch. Existing Supabase data/schema, n8n workflows, RAG implementation, Cloudflare deployments, payment provider configuration, and production financial records were not changed.

## Fixes applied

### 1. Tool idempotency is now actor-bound

**Defect:** The dispatcher fingerprint included tool ID/version, organization ID and arguments, but omitted the authenticated user ID. Within one organization, a second user reusing the same idempotency key and payload could receive the first user's replay response.

**Change:** Added trusted `context.user_id` to the canonical fingerprint. This binds the idempotency reservation and approval payload fingerprint to the authenticated actor without trusting caller/model-supplied identity.

**Regression coverage added:**
- In-memory idempotency key reuse by another actor must return `IDEMPOTENCY_CONFLICT` and must not execute again.
- Durable reservations for two actors must produce different fingerprints.
- Existing durable approval fingerprint fixture now includes the requester identity.

Files:
- `apps/api/src/dang/tools/dispatcher.py`
- `tests/test_tool_dispatcher.py`
- `tests/test_tool_dispatcher_durable.py`

### 2. Billing architecture documentation reconciled with implementation

**Defect:** `docs/billing/architecture.md` incorrectly stated that Google Play purchase activation was not exposed, although `POST /v1/billing/google-play/purchases` exists in the API, along with the account-binding endpoint and RTDN processing.

**Change:** Updated the architecture document to describe the actual API and processing boundary, while retaining explicit production gates for package/product mapping, service account, Pub/Sub OIDC, schema reconciliation and sandbox E2E.

No payment code, payment configuration, ledger data or provider settings were changed.

### 3. Billing API contract encoding corrected

**Defect:** The pagination range documentation contained mojibake characters.

**Change:** Replaced corrupted range notation with readable `1–100` and `0–10000`.

### 4. Integration branch CI coverage enabled

**Change:** Added `integration/**` to the push triggers for:
- `.github/workflows/python-quality.yml`
- `.github/workflows/google-play-rtdn-ordering.yml`

This makes the integration branch eligible for the existing Python and SQL quality jobs; it does not activate n8n workflows or deploy anything.

## Verification performed

- Re-fetched all seven changed implementation/test/docs/workflow files from the integration branch.
- Confirmed the dispatcher contains the actor-bound fingerprint field.
- Confirmed both new regression tests and the durable approval fixture are present.
- Confirmed the billing architecture no longer claims the activation endpoint is absent.
- Confirmed the mobile API pagination text no longer contains the observed mojibake.
- Confirmed both CI workflows include the integration branch trigger.
- GitHub compare reports 8 commits ahead of the targeted-fix baseline, 0 behind, with 7 implementation/test/docs/workflow files modified in this targeted set (plus the earlier phase-review correction in the comparison).

## CI execution blocker — unresolved

GitHub Actions created runs for the integration branch, but jobs failed before a runner was assigned:
- `runner_id = 0`
- empty `runner_name`
- `steps = []`
- job duration approximately 2 seconds
- job log download returns `BlobNotFound` (404)

The latest Python Quality and Google Play RTDN Ordering SQL jobs were re-run once; both again failed before any step output. This is **not evidence of a Python test or SQL migration failure**. The precise Actions-side cause is not available from the job metadata/log endpoint. Tests therefore remain unverified until a runner can execute them.

## Still open — no unsafe shortcuts

1. Recover the seven historical Supabase migration source files or produce a verified restore chain from authoritative backups; do not synthesize or apply replacements to canonical Supabase.
2. Run the full migration chain and SQL suites on a disposable PostgreSQL instance.
3. Reconcile the remaining Cloudflare conversation routes that still use legacy Neon auth/database code with the canonical Supabase identity/data authority.
4. Configure the missing test Worker Supabase bindings out of band and prove a positive real-user-token E2E request.
5. Prove a valid signed request through the complete n8n receiver/verifier/replay-guard path; existing negative tests alone are insufficient.
6. Run RAG tenant-isolation, ingestion/worker, file-format and retrieval integration tests.
7. Run Google Play sandbox lifecycle, pending/acknowledgement, RTDN ordering, cancellation/refund and duplicate-event tests.
8. Reconcile financial ledger, subscription entitlements, usage metering, refunds/credits and provider cost records with invariants and integration tests.
9. Inspect the existing mobile client and wire only missing API/UI behavior.

No canonical Supabase migration, n8n activation, Cloudflare Worker deployment, PR merge, production payment, or production deployment was performed.


## n8n central workflow negative-path test

The existing inactive `DANG — Central Execution Agent` draft was tested without changing or publishing it.

- Workflow ID: `M7cQ53bNKkUCEHto`
- Draft version: `107463e7-5f2b-4311-8c32-f18bf1652a92`
- Test execution: `129`
- Test mode: manual, with pinned trigger input and pinned verifier response (no real Cloudflare request).
- Input: spoofed `VERIFIED_GATEWAY` marker and a forged proof.
- Pinned verifier response: `verified=false`, `SIGNATURE_INVALID`, HTTP 401.
- Actual workflow result: `BLOCKED / SIGNATURE_INVALID`.
- Trusted security context was cleared (`verified=false`, tenant/user null, roles empty).
- `businessOperationExecuted=false`.
- Last executed node: `DANG Reject Unverified Gateway`.
- `DANG Execute WF-040 Orchestrator` was not executed.

This proves the tested negative branch rejects a forged proof in the current draft. It does **not** prove a valid signed request, live Cloudflare verifier, replay Durable Object, or business operation path. The workflow remains inactive and unpublished.


## Additional read-only infrastructure checks

- **GitHub Actions:** After the integration triggers were added, GitHub created both expected runs, but each job still reported zero steps and no runner assignment. Re-running the failed jobs did not produce runner output. No test result can be inferred from these runs.
- **Neon:** Read-only inventory found project `dang-enterprise` (`square-resonance-04790902`) with a ready `production` branch and a ready `dang-migration-validation-2026-11-25` branch. The validation branch contains the existing `dang` application schema, `dang_private` gateway tables, and `neon_auth` tables. The database-table inventory call returned no non-system tables for the production branch's default database; this observation needs confirmation against the intended database name before any conclusion or change. No Neon schema, branch, compute, credential, or data was changed.
- **Supabase:** The connected Supabase MCP returned an authorization error before read-only project inspection could complete. No retry or mutation was attempted. The canonical Supabase project was not accessed or changed.
- **Cloudflare:** Account identity was read only. No Worker, binding, secret, Durable Object namespace, route, or deployment was changed.

## Safe next action

Resolve read-only access to the canonical Supabase project and identify the intended Neon production database name. Then run integration checks against the existing validation environment. Do not copy schemas, change Neon auth ownership, modify Cloudflare bindings, or apply Supabase migrations until the observed topology is reconciled with the repository's canonical architecture.
