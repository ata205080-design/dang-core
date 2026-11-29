# Phase 18 — Branch Scope and Merge Compatibility Audit
Date: 2026-11-29
Target branch: integration/dang-backend-safe-consolidation-2026-11-29

## Purpose
Record cross-branch scope and integration risks before any PR merge. This is a read-only audit; no runtime code, database, n8n workflow, Worker, secret, or deployment was changed.

## PR #1 — Google-only multilingual Agent Core, RAG, and audio providers
Observed open draft PR:
- Head: feature/google-rag-ingestion-completion
- Head SHA: 723ff2a2f0aab015e5c10fe572b5ad85cd678fb9
- Base: feature/tool-execution-core

The changed-file list explicitly includes:
- apps/api/src/dang/audio/__init__.py
- apps/api/src/dang/audio/api.py
- apps/api/src/dang/audio/contracts.py
- apps/api/src/dang/audio/google.py
- apps/api/src/dang/audio/runtime.py
- tests/test_audio_api.py
- tests/test_google_audio.py
- docs/google-audio-models.md

The patch adds a /v1/audio API router and audio provider implementations/tests (speech-to-text, live transcription/audio, and text-to-speech). This conflicts with the currently approved DANG product scope: text-only, no audio/STT/TTS/voice runtime. Do not merge this PR wholesale into the product integration branch. Do not delete the legacy audio implementation or legacy n8n audio-named workflows as part of this audit. Preserve them untouched pending an explicit scope disposition. If useful, isolate/revert only the audio route registration and runtime wiring in a later separately reviewed change, while retaining historical code until callers and dependencies are inventoried.

PR #1 also contains non-audio changes (Agent Core, RAG, provider routing, deployment assets, Supabase migrations and Cloudflare gateway files). Those changes require independent compatibility review; excluding audio does not make the remaining PR automatically safe to merge.

## PR #4 — Transactional operation ledger and outbox
Observed open draft PR:
- Head: feature/operation-ledger-outbox
- Head SHA: 1198029f80dea65716b603f66791210d349c88c0
- Base: feature/tool-execution-core
- 11 changed files; GitHub reports mergeable=true.

Changed files include dispatcher.py, new operation_ledger.py and operation_worker.py, a Supabase migration, SQL tests, Python tests, and operation-ledger docs.

A GitHub mergeable=true result is only a GitHub mergeability signal; it is not an architectural compatibility approval or test pass. The existing DANG baseline already has durable run-step persistence, idempotency reservations, approvals and recovery. PR #4's business-operation ledger/outbox must remain a distinct layer until its atomicity, idempotency scope, transaction boundary, worker ownership, lease/fencing, retry and unknown-outcome semantics are reconciled with existing execution persistence. Do not merge PR #4 wholesale or apply its migration to canonical Supabase.

## Open PR inventory
At audit time, PRs #1–#4 were all open and draft:
- #1 Google-only multilingual Agent Core, RAG, and audio providers
- #2 Document live gateway readiness blockers
- #3 Prevent duplicate gateway idempotency execution
- #4 Transactional operation ledger and outbox

No PR was merged or closed during this audit. The integration branch remains separate from main.

## Required sequence
1. Keep product runtime text-only; preserve legacy audio code/workflows without activating or deleting them.
2. Review PR #1's non-audio changes independently against the safe integration branch and canonical Supabase migration history.
3. Define the composition boundary between existing execution persistence and PR #4's operation ledger/outbox.
4. Restore a reliable test runner and execute the existing Python, Ruff and disposable PostgreSQL test gates.
5. Only after evidence and separate approval, propose narrowly scoped code changes or PRs. No production migration, workflow activation, deployment, or merge is authorized by this audit.

## Evidence limits
The audit used GitHub PR metadata, changed-file inventories and patch excerpts. It did not execute tests, inspect every runtime call path, or prove production behavior. No tests are claimed as passing.


### PR #1 additional wiring observation
The PR #1 `apps/api/src/dang/app.py` patch imports `audio_router`, includes it with `application.include_router(audio_router)`, and stores `audio_runtime` on application state. The `DANG_AUDIO_ENABLED` flag controls whether a runtime is constructed, but the router inclusion itself is unconditional in the patch. Therefore, treating the audio runtime as "disabled by default" does not remove the audio API surface from the FastAPI application. This strengthens the scope conflict: any future text-only integration must keep the audio router out of the active application route table, while preserving the legacy implementation files until separately reviewed. No change was made to PR #1 or the integration branch runtime code.
