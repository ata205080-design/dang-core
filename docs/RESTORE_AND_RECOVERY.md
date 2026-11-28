# DANG Restore and Environment Reconciliation

This guide describes the current recoverability boundary. It is not a production deployment runbook.

## Current state

See `deploy/manifest.yaml` for exact capture counts and limitations.

## Supabase

1. Do not replay the seven historical migration versions: their original SQL files are not present in the checked repository branches.
2. Use `supabase/baseline/catalog-snapshot-2026-11-28.json` only as a reconciliation reference.
3. Recover the authentic SQL from an original workspace/backup if possible.
4. If it cannot be recovered, author a new, clearly labelled baseline from reviewed schema DDL, policies, functions, triggers, extensions and grants. Do not label it as historical migration source.
5. Restore only to a disposable database first. Verify constraints, indexes, RLS policies, functions, triggers, grants, extensions, and application tests before considering any production action.

## n8n

1. Import all 11 `core-workflows*.json` batches under `deploy/n8n/workflows/` into a disposable n8n project; the consolidated manifest covers all 102 unique workflow definitions.
2. Use `deploy/n8n/credentials/manifest-all-2026-11-28.json` and its reference indexes to recreate the 18 credential references out of band. The IDs are instance-specific; remap them in the destination. No credential definitions or values are in Git.
3. Reconnect child-workflow references and confirm all workflow IDs/names resolve in the target instance.
4. Run manual test fixtures only. Keep imported workflows inactive until reviewed.
5. This is a workflow-definition and credential-reference export, not a full n8n instance backup: users, project variables, credential definitions, execution history and instance settings are excluded.

## Cloudflare

1. Treat `deploy/cloudflare/test-gateway/bundle-2026-11-28.json` as the complete 16-file source snapshot; reconstruct it with `scripts/restore_cloudflare_bundle.py`.
2. Recover package manifest, lockfile, build configuration and third-party license metadata before attempting a reproducible build.
3. Follow `docs/CLOUDFLARE_GATEWAY_SUPABASE_AUTH_PLAN.md` to replace Neon Auth with Supabase Auth and RLS-protected tenant membership lookup.
4. Replace the test database binding and n8n webhook-test endpoint only after an isolated end-to-end test.
5. Recreate secret bindings through Cloudflare secret management; never put secret values in Wrangler files or Git.
6. Do not deploy this test Worker to production.

## Release gate

A release candidate is not recoverable until:
- the catalog-derived schema candidate and subsequent migrations can be restored and verified on a clean Supabase-compatible disposable database; historical migration provenance is recovered or formally replaced with a reviewed new baseline;
- the 102 workflow definitions are reviewed for canonical/legacy status and all credential references are recreated and remapped in the target instance;
- the Worker can be built from source with pinned dependencies;
- end-to-end auth, tenant isolation, RBAC, replay/idempotency, and failure handling pass tests;
- CI validates manifests and scans for secret material;
- an operator explicitly approves any production migration, workflow activation, or deployment.


## Cloudflare source reconstruction
The complete 16-file multipart source export is stored at `deploy/cloudflare/test-gateway/bundle-2026-11-28.json`. Reconstruct the original relative file layout with `python scripts/restore_cloudflare_bundle.py --output /tmp/dang-gateway-test-source`. This restores the captured files only; it does not reconstruct the missing package manifest, lockfile, build configuration, or third-party license files, and it does not make the test Worker production-ready.


## Supabase schema baseline candidate
The live catalog snapshot and a generated, review-only DDL candidate are stored under `supabase/baseline/`. The candidate intentionally omits table grants and default privileges because the live project currently grants TRUNCATE to anon/authenticated. A disposable CI-only auth shim is provided in `supabase/tests/baseline_bootstrap.sql`; CI restores the candidate, applies the two additive knowledge migrations, and runs their contract test on a separate PostgreSQL database. This does not reconstruct the seven historical migrations or prove a full production Supabase restore, and it does not authorize production replay.
