# DANG Phase 02 — Existing Module Preservation and Completion Audit

**Status:** Repository-level inventory and contract review recorded. Runtime verification remains open.
**Date:** 2026-11-29
**Repository:** `ata205080-design/dang-core`
**Branch:** `integration/dang-backend-safe-consolidation-2026-11-29`
**Parent baseline:** `e3f579fd1d476e54080b7a032a837cdd0ca1d6aa`

## 1. User's preservation directive

The following modules are existing work. Do not rebuild, replace, delete, or refactor them wholesale:
- Supabase schema, identity, RLS, RPCs, and migration history.
- n8n workflow catalog and workflow definitions.
- RAG ingestion, retrieval, embeddings, OCR, extraction, indexing, queues, workers, and tests.
- Gateway, authentication, authorization, security checks, and guardrails.
- Payment provider verification and subscription lifecycle.
- Financial model, usage metering, append-only billing ledger, and cost records.

Changes are limited to verified defects, missing integrations, and acceptance gaps. Prefer additive, minimal, backward-compatible changes. No production-side action without separate explicit approval.

## 2. Repository inventory confirmed on integration branch

A recursive Git tree inspection returned 408 paths. Existing module evidence includes:

### Supabase and persistence
- Supabase REST and identity adapters.
- Supabase tool registry and durable execution persistence.
- Additive migration and SQL test suites for run/step persistence, approvals, idempotency, recovery, RAG, conversations, billing, Google Play, account deletion, and lease fencing.
- A captured live catalog/security snapshot and generated baseline candidate.

### n8n
- 102 live workflow definitions were inventoried in the connected n8n instance; all were inactive during the read-only inspection.
- Repository contains 11 workflow export batches plus manifests, credential reference batches/manifests, n8n adapter, read-only execution observer, integration tests, and architecture documentation.
- Existing N8nAdapter enforces HTTPS, a minimum-length shared secret, bounded timeout, no redirects, strict result schema, and signed gateway header.
- Existing execution observer is read-only and refuses workflow ID mismatch; it does not start/retry/cancel executions.
- Existing tests cover adapter/dispatcher integration and observer behavior.
- Negative live tests rejected malformed claims and forged HMAC. Positive authenticated live E2E and real external side-effect evidence are still unproven.

### RAG / knowledge
- Existing knowledge package includes ingestion, extraction, token-aware chunking, OCR, malware scanning, embeddings, multilingual normalization, dense + lexical retrieval, optional reranking, Supabase repository, queue, worker, evaluation, and runtime factory.
- Numerous unit and SQL contract tests exist.
- Runtime prerequisites and representative file-format behavior still require controlled integration tests. No RAG rewrite is authorized.

### Security / guardrails / Gateway
- Existing GuardrailEngine revalidates live tool registration, policy, version/workflow identity, schemas, and risk/approval requirements.
- Cloudflare test Gateway source and audit artifacts exist; the live schema reconciliation explicitly classifies the current Worker as a prototype, not production-compatible.
- Recorded mismatch: the Worker uses a Neon Auth issuer/JWKS and test-database Hyperdrive binding, while canonical DANG identity/data authority is Supabase. It also has unresolved tenant membership/RBAC, replay-protection, Durable Object, binding, and positive E2E gates.
- Do not promote or deploy this Worker until those mismatches are reconciled.

### Payment and financial model
- Existing billing API routes include active plans, subscriptions, ledger history, account binding, usage recording, Google Play purchase activation, and authenticated RTDN receipt.
- Existing Google Play verifier checks package/product/subscription state and uses hashed account/provider references rather than persisting raw purchase tokens.
- Existing RTDN receiver authenticates Pub/Sub push identity and processor re-fetches authoritative Play state before applying updates.
- Existing migrations define plan catalog, organization subscriptions, usage rates/records, append-only financial ledger, provider event idempotency, Google Play lifecycle, RTDN processing and ordering.
- Existing tests cover billing API, contracts, catalog/history, Play verifier, subscription activation, RTDN processing and ordering.
- The billing architecture document still contains an older statement that purchase activation is not exposed. The current API code has a purchase activation route. This is a documentation drift to reconcile, not a reason to rewrite billing.
- No production Play package/product mapping, service account, Pub/Sub audience/subscription, provider credentials, canonical migration application, or real-money end-to-end transaction was proven by this repository review. Purchase Pending must not grant entitlement.

## 3. Supabase baseline risks to preserve and resolve carefully

The existing live-schema audit (2026-11-28) records 14 public tables, 75 constraints, 48 indexes, 48 RLS policies, 10 triggers, 4 public functions, 6 extensions, and seven migration ledger entries. Treat this as a historical snapshot, not current live truth.

Critical risks:
1. Seven original migration source files were not present in the inspected repository trees although their versions appeared in the canonical migration ledger. Restore/reproducibility risk must be resolved before canonical migration work.
2. Catalog snapshot/generated baseline candidate are not substitutes for authentic historical migrations.
3. Review SECURITY DEFINER function grants and Auth leaked-password protection; do not revoke or change blindly.
4. Do not drop the 22 historically unused indexes without workload evidence.
5. Existing provider/locale constraints must be reviewed against current product policy before additive changes.
6. DANG canonical Supabase project is `xxcofgrqofonjqrckkze`, as declared by `docs/database/baseline-migrations.json` and confirmed by the live DANG project, seven applied migration versions, DANG table catalog, and Cloudflare Worker URL binding. The earlier `iljeopryjyrngdyzifgz` reference belongs to a separate Universal AI Agent Platform context and is not the DANG project. No DANG DB mutation was performed in this phase.

## 4. Completion classification

| Module | Repository/live evidence | Remaining work |
|---|---|---|
| Supabase | Existing schema, adapters, RLS/RPC and migration/test artifacts | Recover migration history; re-check current live schema; validate clean disposable restore |
| n8n | 102 live inactive workflows, exports, credentials references, adapters and tests | Reconcile workflow graph/versions/credentials; prove valid signed positive E2E; map dependencies; staged activation plan |
| RAG | Broad existing code and unit/SQL tests | Full integration tests, file-format acceptance matrix, tenant isolation, operational worker checks |
| Security/Guardrails | Guardrail engine, gateway code and negative security evidence | Supabase identity/RBAC alignment, positive E2E, secrets/bindings/DO, threat-model and cross-tenant tests |
| Payment | API, Play verification, RTDN, migrations and test suites exist | Reconcile docs, validate configured production provider path in sandbox, lifecycle reconciliation and pending/duplicate/reversal tests |
| Financial model | Usage metering, rate catalog, integer minor-unit append-only ledger, idempotency | Reconcile all revenue/refund/credit/adjustment and supplier-cost flows; verify quotas/entitlements and financial invariants |
| Agent Core / Planner / Executor | Existing modules on development baseline | Review end-to-end wiring and runtime behavior; preserve existing dispatcher/run persistence |
| Mobile client | Not sufficiently assessed by this server repository inventory | Inspect existing app source and map UI/API contracts before implementation |

## 5. Safe next execution sequence

1. Freeze these six existing modules against destructive changes.
2. Resolve documentation drift and create a source-to-runtime contract map.
3. Reconcile Supabase migration history and current schema using read-only inspection and disposable database tests.
4. Test existing RAG, billing, n8n, and guardrail suites on the exact integration commit; collect complete logs.
5. Build positive-path integration tests using disposable tenant/data and sandbox providers.
6. Fix only demonstrated defects with minimal additive patches.
7. Re-test impacted and regression suites, then record evidence and freeze the module.
8. Inspect the existing mobile client and complete only missing UI/API integrations.

## 6. Explicitly not performed

- No changes to existing Supabase schema/data or canonical migrations.
- No activation/publication/edit/deletion of n8n workflows.
- No edits to existing RAG, security, payment, or financial implementation code.
- No production payment, provider webhook, Cloudflare deployment, or production release.
- No PR merge.

This audit is a preservation and completion plan, not a production-readiness certification.


## Superseding live verification addendum — 2026-11-29

The live DANG Supabase project `xxcofgrqofonjqrckkze` is accessible read-only and ACTIVE_HEALTHY. Its seven applied migration versions match the repository baseline manifest exactly; the source SQL files remain absent from the currently inspected repository trees, so restore/reproducibility remains a source-provenance issue, not a missing live migration issue. DANG public tables are present and RLS is enabled in the catalog output. Security Advisor reports two warnings (SECURITY DEFINER execution on `create_organization`; leaked-password protection disabled), Performance Advisor reports 21 unused indexes, and Health Advisor reports no lints. Do not change function grants, Auth settings, or indexes without their own compatibility and impact review.

Neon production is a ready default branch with only the `public` schema in its current database tree; the child validation branch holds the DANG schemas and Neon Auth. This is a separate test/validation topology until the runtime role is explicitly established. Cloudflare's test Gateway URL and Supabase URL binding point to the DANG Supabase project; its n8n destination is a webhook-test URL. n8n central draft is inactive/unpublished and WF-040's module routing remains selection-only. No production service was changed.
