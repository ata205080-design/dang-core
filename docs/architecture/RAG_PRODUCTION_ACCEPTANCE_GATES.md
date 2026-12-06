# DANG RAG Production Acceptance Gates

Status: **Not yet production-approved**  
Last reconciled: 2026-12-06; RAG ingestion/security evidence is tracked on PR #28 head `ac2cbc6d4055366430a8bcda5cde8f42f9b1228b`, and linked evaluation tooling evidence is tracked on PR #31 head `09c75ab8f4b372dc647f20db7878391dd18b0b3f`  
Scope: RAG only. This document does not authorize deployment, production migrations, or changes to voice, UI, authentication, ABAC, guardrails, billing, or agent orchestration.

## Gate 1 — Reproducible database baseline

**Blocked.** The live DANG Supabase migration ledger contains exactly the seven canonical historical versions listed below, but the exact SQL source files are absent from the reviewed repository branch (47 SQL migration files were present in the inspected repository ZIP snapshot; the seven canonical baseline source files were absent):

- `20261116100312_dang_initial_private_schema.sql`
- `20261116100324_dang_security_and_fk_index_hardening.sql`
- `20261116185828_dang_auto_create_profile_on_signup.sql`
- `20261126150525_dang_multitenant_core_v1.sql`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

Do not recreate these under their original timestamps or infer their contents from archive SQL. Recovery must come from an authoritative source (original developer checkout, trusted backup, or verified release artifact). If unrecoverable, design a separately versioned baseline with an explicit schema contract and independent security review; do not silently rewrite history.

A further read-only sweep on 2026-12-06 enumerated all 36 branch heads returned by the repository branches API and recursively inspected each branch tree for the seven exact filenames above. No matching path was present on any branch head; all returned trees were complete (not truncated). This extends the negative search across every currently advertised branch tip, but does not prove that no deleted/unreferenced Git object, external backup, or original developer workstation contains the source.

An additional recovery sweep on 2026-12-06 inspected the connected Library and a 2026-12-01 repository ZIP snapshot, plus the repository's advertised branches. The ZIP contains the later feature migrations and baseline-recovery reports, but not the seven exact historical SQL bodies. The Library's `DANG_POSTGRES17_BASELINE_BUILD_PACKAGE.md` is explicitly draft/non-executable; its historical `dang.*` SQL drafts are a different schema generation and are not accepted as canonical recovery sources. Earlier Phase 211/215/216/217 reports document the same provenance boundary. No archive SQL was copied or executed.

Required evidence before any production migration:
- complete ordered migration inventory and checksums;
- fresh disposable PostgreSQL install from zero;
- replay of every migration in order;
- schema/catalog fingerprint captured after replay;
- RLS and FORCE RLS verified for every tenant-owned relation;
- grants, function owners, SECURITY DEFINER search paths, and RPC execute privileges audited;
- cross-tenant read/write denial tests;
- idempotent retry and interrupted-run recovery tests.

## Gate 2 — Runtime integration

**Blocked by live database prerequisites; runtime is not deployed or verified.** A read-only inspection of the connected DANG Supabase project on 2026-12-06 confirmed:

- Project status: ACTIVE_HEALTHY; PostgreSQL 17.11.
- Applied migration ledger: exactly the seven baseline versions listed in Gate 1; none of these ten later RAG migrations is recorded as applied:
  - `20261126260000_dang_knowledge_persistence_and_retrieval.sql`
  - `20261126265000_dang_knowledge_rpc_contracts.sql`
  - `20261126266000_dang_knowledge_ingestion_queue.sql`
  - `20261126267000_dang_private_knowledge_storage.sql`
  - `20261126268000_dang_knowledge_worker_completion.sql`
  - `20261126269000_dang_knowledge_ingestion_status.sql`
  - `20261126270000_dang_multilingual_lexical_normalization.sql`
  - `20261128125959_dang_knowledge_ingestion_completion.sql`
  - `20261206110000_dang_knowledge_image_mime_support.sql`
  - `20261206120000_dang_knowledge_table_privilege_hardening.sql`
- `public.knowledge_documents` and `public.knowledge_chunks` exist, with RLS enabled and eight policies across the two tables; `FORCE ROW LEVEL SECURITY` is disabled on both relations. The tables are owned by `postgres`; read-only ACL inspection also found `authenticated` had `TRUNCATE`, `REFERENCES`, and `TRIGGER` grants on both tables, which are not constrained by row policies.
- No `dang-knowledge` Storage bucket exists.
- No knowledge ingestion queue/job table exists.
- The current ingestion RPCs `create_knowledge_document`, `search_knowledge_chunks_v2`, and `claim_knowledge_ingestion_jobs` are absent. The database exposes only the earlier `search_knowledge_chunks` retrieval function among the checked knowledge RPCs.
- The inspected knowledge document/chunk tables currently report zero rows.

This is read-only catalog evidence, not an end-to-end upload, OCR, embedding, queue-worker, or retrieval test. It confirms the current RAG application branch is ahead of the live database schema. Do not apply the later RAG migrations until the exact seven baseline source files are recovered and the complete ordered chain has been replayed and reviewed in disposable and staging environments.

Record a reproducible staging run only after those prerequisites are met, including:
- provider/model identifiers and configuration (never secrets);
- upload object ID, document ID, tenant/business ID, and ingestion job ID;
- OCR/extraction, chunk, embedding, and persistence outcomes;
- dense, lexical, and fused retrieval outcomes;
- user-token authorization path;
- latency, retry, timeout, and degraded-mode behavior;
- cleanup and deletion behavior.

Use a disposable non-production project and synthetic or approved test documents only.


## Gate 3 — Golden retrieval evaluation

**Not verified.** Existing metric code is not evidence of a representative quality score.

Create a versioned set of at least 50 reviewed questions from approved business documents. Gate 3 has two linked evidence layers that share a stable case ID:

**A. Retrieval relevance set** (the JSONL format implemented by the RAG gold-set loader):
- stable case ID;
- business/tenant ID;
- question in its original language;
- reviewer-confirmed relevant chunk IDs and source document IDs;
- language/script tag, reviewer identity, timezone-aware review timestamp, and explicit approval.

**B. Answer-quality labels** (a separate reviewed artifact; not currently parsed by the retrieval JSONL loader):
- the same stable case ID;
- answerability label (answerable / unanswerable);
- expected key facts or a short reference answer grounded in the approved source;
- reviewer approval and source references.

The retrieval loader supports retrieval metrics only. A separate answer-quality JSONL validation loader was added on PR #30 branch `feature/dang-rag-goldset-loader` (commit `cfa1d575b02f28aeae94e46256c9e569158853d4`); it validates reviewed labels only and does not calculate answer correctness. PR #31 adds `validate_linked_evaluation_datasets` on branch `feature/dang-rag-linked-evaluation-bundle`; it rejects empty, duplicate, or mismatched case-ID sets and now also requires matching business/organization UUIDs for each linked case. On head `09c75ab8f4b372dc647f20db7878391dd18b0b3f`, RAG Quality run #79 passed: 139 RAG tests, RAG-scoped Ruff, and all isolated PostgreSQL bootstrap, migration, tenant-isolation, ingestion, worker, storage, multilingual normalization, RPC-grant, and image-MIME checks. This is disposable CI evidence, not a live DANG database or runtime test. No real reviewer-approved 50-question dataset has been supplied or scored; the bundle validator does not score answer quality or replace human review. Do not mix the two schemas or claim either loader alone completes Gate 3.

Do not fabricate expected answers or use generated labels as ground truth. Keep source text and questions in the same language; translation is not required.

Measure at minimum:
- Recall@5 and Recall@10;
- MRR@10 and nDCG@10;
- answer correctness and groundedness, reviewed against source passages;
- unanswerable-question abstention rate;
- cross-tenant leakage count (must be zero).

Release target: at least 90% answer correctness on the reviewed 50-case set, with zero cross-tenant leakage. Report per-language and aggregate results, plus the exact dataset and code revision. A single aggregate score must not conceal a failing language.

## Gate 4 — Regression and security

Required automated and staging evidence:
- RAG unit and integration tests pass;
- OCR tests cover malformed files, MIME mismatch, limits, timeout, and unavailable engine;
- tenant isolation tests cover dense, lexical, reranked, document-scoped, and ingestion paths;
- reranker cannot add, duplicate, or change tenant ownership of candidates;
- user-token authorization is enforced at the database boundary;
- upload malware scanning and private storage policies remain enabled;
- Tesseract must be present at runtime and every configured OCR language pack must pass the startup `--list-langs` preflight; this proves installation, not OCR recognition accuracy;
- application roles have no `TRUNCATE`, `REFERENCES`, or `TRIGGER` privileges on knowledge tables (RLS does not protect against `TRUNCATE`);
- deletion and re-ingestion do not leave stale chunks or embeddings.


A RAG-only additive migration `20261206120000_dang_knowledge_table_privilege_hardening.sql` now revokes those three non-row-scoped privileges from `PUBLIC`, `anon`, and `authenticated`. A separate read-only inventory found `authenticated` also has `TRUNCATE` on 12 other public tables (14 public tables total including the two knowledge tables). Those non-RAG tables are explicitly outside this RAG-only patch and require a separate platform-wide security review; do not broaden this migration to them. A dedicated SQL regression test checks both application roles, and the RAG workflow simulates the legacy broad grant before applying the migration. RAG Quality run #85 passed the migration and regression test in disposable PostgreSQL after simulating the legacy broad grant. Until the migration is applied through a reviewed release path, treat this as a confirmed live-database security finding, not a resolved production issue.

## Current known CI evidence

Latest linked-evaluation branch evidence (PR #31 head `09c75ab8f4b372dc647f20db7878391dd18b0b3f`):
- RAG Quality run #79: **139 passed**;
- RAG-scoped Ruff: passed;
- disposable PostgreSQL bootstrap and all RAG migration/SQL checks: passed, including tenant isolation, ingestion queue and worker fencing, ingestion status, private Storage RLS, multilingual lexical normalization, RPC grants, and JPEG/PNG MIME support;
- repository Python Quality run #5504: **553 tests passed**, but repository-wide Ruff failed on the pre-existing unrelated `I001` at `tests/test_cloudflare_assembly.py:1:1`.

This latest CI evidence is branch-scoped and uses a disposable PostgreSQL database. It does not verify the live DANG database, historical migration provenance, external provider credentials, or an end-to-end staging runtime.

At the reviewed baseline SHA:
- RAG Python suite: 105 passed;
- repository Python suite: 519 passed;
- RAG-scoped Ruff: passed;
- repository-wide Ruff: has an unrelated existing import-order failure in `tests/test_cloudflare_assembly.py`.

Latest RAG ingestion/security branch evidence (PR #28 head `ac2cbc6d4055366430a8bcda5cde8f42f9b1228b`):
- RAG Quality run #98: **117 passed**; RAG-scoped Ruff passed.
- The isolated PostgreSQL workflow deliberately granted `ALL PRIVILEGES` to `authenticated` on both knowledge tables to reproduce the live legacy ACL, then applied the new privilege-hardening migration. The dedicated regression SQL test passed, confirming `anon` and `authenticated` do not retain `TRUNCATE`, `REFERENCES`, or `TRIGGER` on either knowledge table.
- Runtime startup now fails closed if `DANG_CLAMAV_HOST` is absent, if Tesseract is unavailable, or if any configured `DANG_OCR_LANGUAGES` pack is missing. OCR preflight is bounded by a 10-second subprocess timeout; tests cover missing binary/language and timeout.
- ClamAV regression coverage includes clean, infected, unavailable, malformed-response, oversized, and empty-payload cases; all are included in the RAG Quality test/lint commands.
- Repository Python Quality run #5523: **527 tests passed**; repository-wide Ruff failed only on the pre-existing unrelated `I001` at `tests/test_cloudflare_assembly.py:1:1`.

These results are CI evidence only. Disposable-schema SQL tests do not establish that the real DANG database has the required schema or migration history.

## Final release decision

The RAG release remains **NO-GO** until Gates 1–4 have attached evidence and been reviewed. Do not merge, deploy, run production migrations, or claim production readiness based solely on unit tests.
