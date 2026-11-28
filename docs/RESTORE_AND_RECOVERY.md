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

1. Import `deploy/n8n/workflows/core-workflows-2026-11-28.json` into a disposable n8n project.
2. Recreate credentials out-of-band using the credential types referenced by nodes. Never import credential values from Git.
3. Reconnect child-workflow references and confirm all workflow IDs/names resolve in the target instance.
4. Run manual test fixtures only. Keep imported workflows inactive until reviewed.
5. This export contains 10 selected workflows, not the full 102-workflow instance. Do not call it a complete backup.

## Cloudflare

1. Treat `deploy/cloudflare/test-gateway/worker.js` as a source snapshot, not a complete deployable bundle.
2. Restore all bundled modules from the authoritative multipart export or rebuild them from pinned dependencies.
3. Replace the Neon Auth issuer/JWKS with the approved identity authority and implement tenant membership/RBAC lookup.
4. Replace the test database binding and n8n webhook-test endpoint only after an isolated end-to-end test.
5. Recreate secret bindings through Cloudflare secret management; never put secret values in Wrangler files or Git.
6. Do not deploy this test Worker to production.

## Release gate

A release candidate is not recoverable until:
- the database can be restored from versioned DDL to a clean disposable database;
- canonical n8n workflows are fully exported and credential references are documented;
- the Worker can be built from source with pinned dependencies;
- end-to-end auth, tenant isolation, RBAC, replay/idempotency, and failure handling pass tests;
- CI validates manifests and scans for secret material;
- an operator explicitly approves any production migration, workflow activation, or deployment.


## Cloudflare source reconstruction
The complete 16-file multipart source export is stored at `deploy/cloudflare/test-gateway/bundle-2026-11-28.json`. Reconstruct the original relative file layout with `python scripts/restore_cloudflare_bundle.py --output /tmp/dang-gateway-test-source`. This restores the captured files only; it does not reconstruct the missing package manifest, lockfile, build configuration, or third-party license files, and it does not make the test Worker production-ready.


## Supabase schema baseline candidate
The live catalog snapshot and a generated, review-only DDL candidate are stored under `supabase/baseline/`. The candidate intentionally omits table grants and default privileges because the live project currently grants TRUNCATE to anon/authenticated and has broad default ACLs. A disposable CI-only auth shim is provided in `supabase/tests/baseline_bootstrap.sql`; CI tests the candidate on a separate PostgreSQL database. This does not reconstruct the seven historical migrations and does not authorize production replay.
