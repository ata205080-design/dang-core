# DANG Infrastructure Reproducibility Audit

Audit date: 2026-11-28
Scope: read-only inspection of GitHub, n8n and the canonical Supabase project.
No production migration, n8n publication, Cloudflare deployment, or production data write was performed.

## Executive result

The repository is not yet a complete, reproducible backup of the deployed DANG environment.

| Surface | Observed state | Reproducibility |
|---|---|---|
| GitHub | Application code, tests, documentation and additive RAG migrations exist on the PR branch | Partial |
| n8n | All 102 workflow definitions exported in 11 sanitized JSON batches; all observed inactive | Definitions versioned; credentials and instance state excluded |
| Supabase | Seven historical migration files remain missing; live catalog snapshot and generated schema candidate are versioned and tested on disposable PostgreSQL | Partial; historical chain and Supabase-managed state not recovered |
| Cloudflare | Complete 16-part test Worker source snapshot and test-only Wrangler configuration are versioned | Source captured; dependency lock/license and production readiness unresolved |

## GitHub

- Repository: `ata205080-design/dang-core`
- Development branch: `feature/google-rag-ingestion-completion`
- PR #1 remains open and draft; it is not merged.
- PR head at audit time: `ae9210c75f35a476b0d6a7c58ae29ab341855a72`
- GitHub Actions run 271 for that head completed successfully.
- The CI database is an isolated PostgreSQL/pgvector test instance. It is not a full clone of the canonical Supabase project.

## n8n inventory

- Project inventory returned 102 workflows; all were inactive at the time of inventory.
- Full workflow definitions, node parameters, connections, settings and tags were retrieved and exported for all 102 workflows. The 10 initial core workflows received the first focused manual review; the remaining workflows still need semantic/logic review before being designated canonical.
- Credential objects and values are excluded from all exported JSON; credential types/references must be recreated out of band.
- The WF-020 Google v2 and WF-027 Google v2 workflows include HTTP Request nodes and Google credential references.
- The inventory contains parallel legacy, current, and test workflows. A canonical workflow set and export policy are still required.
- No workflow was published or activated during this audit.

## Supabase migration history

The canonical Supabase project is healthy. Its migration history contains exactly these seven versions:

1. `20261116100312 dang_initial_private_schema`
2. `20261116100324 dang_security_and_fk_index_hardening`
3. `20261116185828 dang_auto_create_profile_on_signup`
4. `20261126150525 dang_multitenant_core_v1`
5. `20261126150631 dang_rls_hardening_and_fk_delete_scope`
6. `20261126150925 dang_rls_tenant_scoping_and_rag_v1`
7. `20261126151030 dang_rls_policy_performance_and_fk_indexes`

The corresponding seven SQL filenames were checked on:
- `main`
- `feature/tool-execution-core`
- `feature/google-rag-ingestion-completion`

All 21 path checks returned not found. Do not recreate these historical migrations by guessing.

A read-only catalog inspection confirmed the current public schema contains the expected DANG tables, constraints, and RLS policies. That catalog state is useful as a reconciliation reference, but it is not a substitute for the original migration SQL or a complete, tested schema dump.

Two later additive SQL migrations exist on the development branch:
- `20261128125959_dang_knowledge_ingestion_completion.sql`
- `20261128134000_dang_revoke_client_truncate_privileges.sql`

They are source-only and were not applied to the canonical project during this audit.

## Remaining remediation

1. Recover the authentic seven baseline migration files from an authoritative source (original workspace, backup, or verified deployment artifact). If they cannot be recovered, retain the clearly labelled catalog-derived candidate and never claim it is the historical chain.
2. Review and define least-privilege table grants and default privileges. The live catalog includes TRUNCATE for anon/authenticated and broad default ACLs; the generated candidate intentionally omits these grants.
3. Identify canonical versus legacy/test workflows and review workflow logic before any import/publication. All 102 definitions are captured, but credentials, users, project variables, execution history and instance settings are not.
4. Complete Cloudflare dependency provenance, lockfile/build configuration and license recovery; then replace Neon Auth/test database/webhook-test dependencies with the approved Supabase identity and tenant-RBAC design.
5. Validate a full Supabase-compatible clean-room restore and end-to-end tenant isolation before production release.

## Safety and deployment gates

- Never commit API keys, OAuth tokens, service-role keys, webhook secrets, or credential payloads.
- Keep production n8n workflows inactive until explicitly approved.
- Do not apply the two source-only migrations to the canonical Supabase project without explicit approval.
- Do not deploy or change Cloudflare production resources without explicit approval.
- Treat the current PR CI success as code/test evidence only, not proof of live Google API, n8n, or production database integration.


## Final n8n capture verification

A recursive re-inventory and a second detail retrieval pass completed the export:
- 102/102 workflow definitions exported across 11 JSON files.
- 102 unique workflow IDs, zero duplicates.
- All 102 were observed inactive.
- The consolidated manifest was regenerated and committed.
- A repository-side validator checks JSON parsing, ID uniqueness, inactive state, manifest counts, Supabase snapshot structure, and secret-like patterns.
- GitHub Actions PR run 495 for commit `05d70f854eb491753e4aeecda8cf6643e95014ed` completed successfully: lint, isolated baseline restore, both additive knowledge migrations and their contract test, n8n credential-reference validation, deployment snapshot/secret validation, Cloudflare bundle reconstruction, and the full pytest suite all passed.

This is not a complete n8n instance backup; see `deploy/n8n/README.md`.


## Cloudflare source capture completion
The full Cloudflare multipart content response was captured as `deploy/cloudflare/test-gateway/bundle-2026-11-28.json` (16 files, including the Worker entrypoint and bundled modules). A safe reconstruction script was added at `scripts/restore_cloudflare_bundle.py`; CI now validates part counts, unique relative paths, content lengths, required entrypoint, and secret-like patterns. This closes the source-file capture gap but not the dependency provenance/license, build reproducibility, identity-authority, tenant-RBAC, or production deployment gaps.


## n8n credential-reference inventory

A second read-only pass inspected credential references on all 102 workflow definitions. The repository now includes a 12-batch sanitized reference map covering 102 unique workflows and 18 node-to-credential references across three credential types: Google Gemini, HTTP Header Auth, and Supabase API. It records only credential type, display name and n8n-instance-specific ID. Credential definitions and secret values remain outside Git. Destination n8n imports must recreate credentials out of band and remap node references.


The Cloudflare Supabase Auth migration design and source-level implementation are documented at `docs/CLOUDFLARE_GATEWAY_SUPABASE_AUTH_PLAN.md`; the updated Worker source is on the PR branch but has not been deployed.


## Gateway Supabase-auth implementation checkpoint — 2026-11-28

The test Worker agent-execution route now authenticates with Supabase Auth `/auth/v1/user`, performs an RLS-protected self-membership lookup scoped to the returned user ID and requested organization, requires one active membership, and derives role/department from the database row. It does not use a Supabase service-role key. Request bodies are bounded to 24 KB and the gateway emits a canonical short-lived HMAC envelope.

The inactive n8n Central Execution Agent calls the Worker HMAC verifier and Durable Object replay guard before applying trusted identity and passing it to WF-040; these changes exist only in the PR branch. Manual negative-path execution 103 rejected a forged verified flag and returned BLOCKED with tenant/user context cleared. The central workflow and its batch snapshot are synchronized and remain inactive.

Outstanding blockers:
- The deployed test Worker is missing `DANG_SUPABASE_URL` and `DANG_SUPABASE_PUBLISHABLE_KEY` bindings; no live Supabase token test can run until configured out of band.
- The PR branch now contains a separate Worker HMAC verifier and SQLite Durable Object replay guard, and the inactive n8n draft calls that verifier. These changes have not been deployed or proven end-to-end; the live Worker still runs the prior source.
- Conversation endpoints remain on legacy Neon test auth/database.
- No Worker deployment, workflow activation, or canonical Supabase migration was performed.

CI evidence: PR run 549 for commit `db0424946e6fa5cb2de1d0df30c6366bda4d7ca4` passed the full pytest suite, lint, isolated database baseline/migration checks, deployment snapshot validation and Worker JavaScript syntax check. Newer n8n snapshot/security-documentation commits are queued in PR run 567 and have not yet been claimed as passed.


## HMAC and replay protection source checkpoint — 2026-11-28

The PR branch now includes `/v1/gateway/verify`, Web Crypto HMAC verification, a SQLite-backed Durable Object with one-time JTI consumption and expiry cleanup, and an n8n HTTP Request verifier node followed by a trusted-identity application node. The export and manifests were refreshed. These are source snapshots only: no Worker deployment, Durable Object namespace provisioning, n8n publication, or production setting change was performed. Live test still requires Supabase URL/publishable-key bindings and verification of the reused Header Auth credential's header name.
