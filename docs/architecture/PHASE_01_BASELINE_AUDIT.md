# DANG Phase 01 — Baseline Inventory and Preservation Audit

**Status:** Audit baseline recorded; implementation changes not yet started.
**Audit date:** 2026-11-29
**Integration branch:** `integration/dang-backend-safe-consolidation-2026-11-29`
**Base commit:** `74aa522d8485af77ced697f16e1d0b0a01b55795`

## 1. Non-negotiable preservation rules

- Extend the existing DANG codebase; do not rebuild completed modules.
- Preserve the existing RAG ingestion, retrieval, embeddings, OCR, queue, worker, repository, tests, and migrations.
- Preserve the existing 102 n8n workflow drafts and their version history.
- DANG is a text-first product. Do not add voice, STT, TTS, or telephony scope.
- Do not apply migrations to canonical Supabase project `iljeopryjyrngdyzifgz` without separate explicit approval.
- Do not activate/publish n8n workflows, deploy Cloudflare Workers, merge pull requests, or deploy production without separate explicit approval.
- Never copy credential secrets into source control or audit artifacts.

## 2. n8n live inventory

Read-only live inventory returned **102 workflows** across 10 folders plus project root. All 102 were inactive at the time of inspection. The DANG team project was visible in the connected n8n instance.

The existing workflow catalog covers:
- User, role, access, department, and tenant management.
- AI request gateway, context building, Gemini execution, model routing/fallback, usage tracking, response validation, and guardrails.
- Knowledge ingestion, extraction, classification, chunking, vector indexing, hybrid retrieval, RAG context, permissions, and versioning.
- MCP gateway/discovery/tool execution, API connectors, webhook and credential management, integration registry, and connector health.
- Service registry, provider discovery/comparison, model lifecycle, health, quota, cost, provisioning, renewal, and recovery.
- Billing, payment verification, subscription lifecycle, usage billing, and revenue/cost reporting.
- Security monitoring, prompt-injection defense, SSRF protection, anomaly detection, backup/restore, incident management, audit logs, notifications, and reporting.
- Central execution agent, task planner, tool selector/executor, observation/loop, approval manager, job queue, workflow recovery, and task history.

### Central execution agent

The inactive draft `DANG — Central Execution Agent` has 9 nodes, including:
- Webhook ingress with HTTP Header Auth.
- API envelope normalization.
- Cloudflare proof verification.
- Authenticated envelope validation.
- An explicit gateway verification IF gate.
- A reject path that blocks unverified requests.
- A child-workflow handoff to the WF-040 orchestrator on the verified branch.

The workflow is not published and has no active version. Its current graph and credentials must be reviewed before any changes.

### Existing n8n execution evidence

Read-only inspection of manual executions 127 and 128 confirmed that malformed claims and forged HMAC proofs were rejected with `PROOF_CLAIMS_INVALID` and `SIGNATURE_INVALID`, respectively. Both ended in `BLOCKED`, cleared trusted identity, and reported `businessOperationExecuted: false`.

These are negative-path security checks only. They do **not** prove a valid authenticated request can complete the positive path, and they do not prove production readiness. Execution 126 also blocked a request after a gateway HTTP 404.

### n8n credential hygiene

The repository audit records 18 node-to-credential references across three credential types (Google Gemini, HTTP Header Auth, and Supabase API). Only sanitized reference metadata is tracked; secret values must remain out of source control. Destination credential IDs require out-of-band remapping.

Some legacy audio-named workflows appear in the n8n inventory. They are out of current DANG scope; do not delete or alter them during this project without a separate review.

## 3. Existing RAG baseline

The integration base already contains a substantial RAG implementation under `apps/api/src/dang/knowledge/`, including:
- Ingestion pipeline and token-aware chunking.
- Google Gemini embeddings and language detection.
- Document extraction, PDF OCR, and malware scanning integrations.
- Supabase knowledge repository and ingestion queue.
- Background ingestion worker.
- Hybrid dense + lexical retrieval and optional reranking.
- Runtime and runtime factory.

The repository also contains a broad RAG test suite and multiple knowledge migrations/SQL contract tests. This is an existing implementation to validate and integrate, not a module to recreate.

Runtime configuration currently requires explicit Google API credentials, a local tokenizer file, ClamAV configuration, OCR configuration, and a 1024-dimensional embedding contract. These environment/runtime prerequisites must be verified in a controlled test environment before claiming operational readiness.

## 4. Repository and pull-request baseline

Repository: `ata205080-design/dang-core`.

- PR #1: Google-oriented multilingual Agent Core and RAG; open Draft.
- PR #2: Gateway readiness audit documentation; open Draft.
- PR #3: Gateway replay/idempotency hardening; open Draft and used as the integration branch base.
- PR #4: transactional operation ledger/outbox; open Draft, source-only migration, not wired into the production runtime.

PR #4 must not be merged wholesale. Its operation ledger/outbox needs compatibility review against the existing dispatcher, persistence contracts, schema, membership model, and migration history before selective integration.

The repository documentation reports that the original seven Supabase migration files are absent from repository trees while their versions exist in the canonical migration ledger. This is a restore/reproducibility risk; later additive migrations do not replace the missing historical migrations.

## 5. Canonical data and deployment boundaries

Canonical Supabase project remains `iljeopryjyrngdyzifgz`. No canonical database write or migration was performed during this phase.

The Cloudflare Gateway work is source/test-branch work. The test Worker still has recorded missing Supabase bindings and requires positive authenticated end-to-end verification, Durable Object provisioning, and configuration alignment. No Worker deployment was performed.

No n8n workflow was activated or published. No PR was merged. No production deployment was performed.

## 6. Phase 01 exit criteria

Phase 01 is complete only when the following read-only inventories are reconciled against the same integration baseline:
1. Full repository tree and module/test inventory.
2. All 102 n8n workflow graphs, dependencies, credential references, and workflow versions.
3. Supabase canonical schema, migration ledger, grants, RLS, functions, and disposable restore path.
4. Cloudflare Worker source, bindings, Durable Object configuration, and Gateway contract.
5. Existing tests/CI status with actionable logs and exact commit SHAs.
6. Cross-module dependency map and duplicate/conflicting implementations.

## 7. Next phase

**Phase 02 — Architecture and compatibility review.** Compare existing Agent Core, dispatcher/persistence, RAG, n8n, Gateway, and Supabase contracts. Produce a minimal-change integration plan and a conflict/dependency matrix before editing implementation code.

---
This document records observed baseline facts and historical repository evidence. It is not a production-readiness certification.
