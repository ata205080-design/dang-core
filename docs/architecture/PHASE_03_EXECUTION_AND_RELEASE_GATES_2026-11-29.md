# Phase 03 — Execution and Release Gates

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`

## Scope and safety

This phase continues read-only verification and low-risk documentation/CI review. It does not modify runtime behavior, Supabase data/schema, Neon branches, Cloudflare Worker deployments/bindings, n8n workflows/credentials, or Production.

## 1. GitHub Actions runner availability

The integration branch has the `Python Quality` workflow configured for pushes to `integration/**`. The workflow already invokes:

```sh
python scripts/check_migration_baseline.py --strict
```

Recent runs (including run IDs `46248296720` and `46248577563`) fail in approximately 1–2 seconds. GitHub API reports a job named `test` but no runner start timestamp, no steps, and no logs. This is not evidence that pytest, lint, SQL, or migration checks failed; those steps did not begin. Root cause is likely runner allocation/Actions availability or account quota/configuration, but cannot be proven from available run metadata. Do not change application code to address an infrastructure-level run failure.

## 2. Migration provenance gate

The live DANG Supabase migration ledger contains the same seven baseline migration versions and names as `docs/database/baseline-migrations.json`. The exact original SQL source files are absent from every inspected repository branch/tree, and GitHub path history for three representative exact filenames returns no commits.

The repository already has:
- `apps/api/src/dang/database/migration_baseline.py`
- `scripts/check_migration_baseline.py`
- `tests/test_migration_baseline_guard.py`

The strict gate intentionally fails when any of the seven already-applied baseline SQL source files are absent. The test suite explicitly verifies that this condition is detected and that missing SQL is not synthesized. Keep this release gate strict. Do not recreate migration SQL from the current live schema: that would not restore original migration semantics/history and could create unsafe replay behavior. Recover exact original source from the original authoring artifact/backup or a verified deployment artifact before declaring repository migration reproducibility complete.

## 3. Tool dispatcher idempotency

Read-only review of `apps/api/src/dang/tools/dispatcher.py` confirms the idempotency fingerprint includes:
- tool ID and tool version
- organization ID
- authenticated actor user ID
- canonicalized tool arguments

The dispatcher returns `IDEMPOTENCY_CONFLICT` when an existing key is reused with a different fingerprint. This addresses actor-crossing replay at the dispatcher fingerprint layer. Preserve this behavior. Do not import PR4's separate operation-ledger schema as a replacement for existing execution persistence without defining the two persistence layers' responsibilities and transaction boundary.

## 4. n8n and Gateway positive-path gate

Negative forged-proof rejection is evidenced. Positive authenticated E2E is not. Central Execution Agent and WF-040–WF-048 remain inactive/unpublished. The Gateway test Worker is byte-identical to the repository worker source and its Supabase-backed agent route is configured for the DANG canonical project. The legacy Neon-backed conversations route remains present; caller inventory is required before retirement.

Required controlled positive-path evidence:
1. disposable Supabase test user and active organization membership;
2. same bearer token accepted by Supabase Auth and membership lookup;
3. signed Gateway proof accepted by the verifier;
4. valid JTI/idempotency accepted once and duplicate rejected;
5. n8n test webhook accepts the authenticated envelope;
6. tool dispatcher authorizes the correct tenant/actor and returns a schema-valid result;
7. a denied/unauthorized actor produces no business side effect.

No such live positive-path test was run in this phase.

## 5. Remaining gates by subsystem

| Subsystem | Current evidence | Next gate |
|---|---|---|
| Supabase | project, 7 ledger entries, RLS/table/policy catalog verified | recover original migration sources; enable leaked-password protection after impact review |
| Cloudflare | test Worker source/bindings and route split verified | positive Supabase user path + HMAC/JTI/replay E2E |
| n8n | negative signature rejection verified; drafts inactive | positive test-webhook round trip and contract validation before any activation |
| Neon | production/default and validation branches inspected | confirm intended runtime role; no schema copy/promotion until approved |
| RAG | extensive existing implementation/tests inventoried | run ingestion/retrieval/OCR/malware tests in controlled CI environment with required credentials/config |
| Payment/finance | routes, Play verifier, RTDN, ledger migrations/tests inventoried | sandbox purchase/RTDN E2E and reconcile refunds/credits/cost accounting |
| Agent Core | dispatcher validates tenant/tool/version/schema/approval/idempotency | end-to-end Planner → tool → persistence → recovery tests |
| Mobile | external mobile callers not fully inventoried | identify callers of legacy Gateway routes before deprecation |

## 6. Changes made

Only this release-gate audit document is added in this phase. No executable source or live provider resource was changed. CI tests remain unexecuted because GitHub did not allocate a runner; do not describe them as passed or failed at test level.
