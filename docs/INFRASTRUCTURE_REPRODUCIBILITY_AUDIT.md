# DANG Infrastructure Reproducibility Audit

Audit date: 2026-11-28
Scope: read-only inspection of GitHub, n8n and the canonical Supabase project.
No production migration, n8n publication, Cloudflare deployment, or production data write was performed.

## Executive result

The repository is not yet a complete, reproducible backup of the deployed DANG environment.

| Surface | Observed state | Reproducibility |
|---|---|---|
| GitHub | Application code, tests, documentation and additive RAG migrations exist on the PR branch | Partial |
| n8n | 102 workflows are present in the n8n project; all 102 were reported inactive in the inventory snapshot | Not yet versioned in Git |
| Supabase | Seven migrations are recorded in the canonical project's migration history; their original SQL files are absent from all three checked Git branches | Not reproducible from repository |
| Cloudflare | Worker/configuration comparison not completed in this audit | Unknown |

## GitHub

- Repository: `ata205080-design/dang-core`
- Development branch: `feature/google-rag-ingestion-completion`
- PR #1 remains open and draft; it is not merged.
- PR head at audit time: `ae9210c75f35a476b0d6a7c58ae29ab341855a72`
- GitHub Actions run 271 for that head completed successfully.
- The CI database is an isolated PostgreSQL/pgvector test instance. It is not a full clone of the canonical Supabase project.

## n8n inventory

- Project inventory returned 102 workflows; all were inactive at the time of inventory.
- Full workflow details were inspected for ten core workflows: WF-010, WF-013, WF-020 legacy, WF-020 Google v2, WF-024, WF-027 Google v2, WF-040 through WF-043.
- Google credential slots are referenced by type only (for example `googlePalmApi`); no credential secret values were read.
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

## Required remediation

1. Recover the authentic seven baseline migration files from an authoritative source (original workspace, backup, or verified deployment artifact).
2. If the original source cannot be recovered, create a clearly labelled schema-baseline snapshot from the live catalog, review it, and test it on a disposable database. Do not pretend it is the historical migration chain.
3. Export n8n workflows as sanitized JSON, preserving node definitions and connections while excluding credential secrets and instance-specific secret material. Add a manifest with workflow ID, name, version ID, active state, export timestamp, and checksum.
4. Identify canonical versus legacy/test workflows before designating deployable workflows.
5. Capture Cloudflare Worker source and non-secret configuration in version control; retain secrets only in the platform secret store.
6. Add CI checks for workflow JSON validity, migration ordering, secret leakage, and clean-room restore.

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
- The new validator step passed in GitHub Actions run 336 for commit `931dcfcfc19d265c4498a2ddd1974fe95bed1447`.

This is not a complete n8n instance backup; see `deploy/n8n/README.md`.


## Cloudflare source capture completion
The full Cloudflare multipart content response was captured as `deploy/cloudflare/test-gateway/bundle-2026-11-28.json` (16 files, including the Worker entrypoint and bundled modules). A safe reconstruction script was added at `scripts/restore_cloudflare_bundle.py`; CI now validates part counts, unique relative paths, content lengths, required entrypoint, and secret-like patterns. This closes the source-file capture gap but not the dependency provenance/license, build reproducibility, identity-authority, tenant-RBAC, or production deployment gaps.
