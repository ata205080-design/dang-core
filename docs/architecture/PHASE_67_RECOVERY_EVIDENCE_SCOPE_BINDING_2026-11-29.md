# Phase 67 — Recovery Evidence Scope Binding

Date: 2026-11-29

## Finding

The recovery handler re-reads the persisted step and re-queries n8n before verifying a completed external effect. However, the handler previously accepted any non-empty evidence reference returned by its observer protocol implementation. The production n8n observer generates a deterministic reference, but the handler itself did not enforce that the evidence reference was bound to the exact persisted workflow and execution IDs.

## Change

Updated `SupabaseRecoveryActionHandler` to:
- require workflow and execution references to be non-empty strings;
- require the execution ID to match the recovery plan and persisted step;
- derive the expected evidence reference from the exact persisted workflow and execution IDs;
- defer recovery unless the observer returns that exact reference, a successful status, and structured result evidence.

The independent business-effect verifier is still mandatory. The handler never dispatches or retries the external workflow.

Added a regression test proving that a successful observer response carrying another workflow/execution reference cannot invoke the verifier or persist the step as succeeded.

## Safety and verification

- Source, test, CI workflow, and this document were fetched back from the safe integration branch.
- Recovery remains read-only with respect to n8n; only a verified step transition is written through the existing lease-fenced Supabase RPC.
- No live n8n, Supabase, Cloudflare, Neon, payment, secrets, scheduler, or deployment configuration was changed.
- Tests and Ruff have not executed because recent GitHub Actions jobs have `runner_id=0` and zero steps.
- Phase 67 is source-updated but **not verified/frozen**.
