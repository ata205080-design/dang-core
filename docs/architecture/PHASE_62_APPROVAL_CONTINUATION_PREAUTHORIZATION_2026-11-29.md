# Phase 62 — Approval Continuation Pre-Authorization

Date: 2026-11-29

## Scope

Harden the existing approved-execution continuation path without changing the product architecture, database state, n8n workflows, credentials, or deployment.

## Finding

The continuation dispatcher already checked approval identity, expiry, requester, immutable snapshot fingerprint, current tool version, and execution idempotency. However, it loaded the private approved execution snapshot before the final dispatch authorization check. A tool that had since been disabled, moved out of the tenant scope, or disallowed for the requester's current role could therefore cause an unnecessary read of the private snapshot before rejection.

## Change

In `apps/api/src/dang/tools/dispatcher.py`, continuation now:

1. Resolves the current tool and verifies its approved version.
2. Reconstructs the current execution permission from the authenticated role.
3. Calls the existing `authorize_tool` policy before loading the private snapshot.
4. Fails closed on disabled tools, tenant mismatch, or role/permission denial.
5. Retains the later dispatch-time authorization check as defense in depth.

No authorization is inferred from model output or caller-supplied permissions.

## Regression coverage

Added assertions/tests in `tests/test_approval_continuation.py` for:
- A role that no longer has access is rejected before snapshot retrieval.
- A disabled tool is rejected before snapshot retrieval.
- A tenant-bound tool from another organization is rejected before snapshot retrieval.

Existing exact-snapshot, approval requester, expiry, tool-version, idempotency, and execution-once coverage remains in place.

## Verification status

- GitHub branch writes were fetched back and confirmed.
- Python tests and Ruff were not executed in this environment.
- GitHub Actions runs observed for the preceding commits completed with `runner_id=0` and no job steps; this is an infrastructure/runner limitation, not evidence of a test failure or pass.
- The latest test commit did not yet expose a completed CI status at the time of this record.
- No live SQL was executed and no Supabase, n8n, Cloudflare, Neon, payment, secret, scheduler, or production setting was changed.

## Gate

Phase 62 is source-updated but **not verified/frozen** until a runner executes the focused approval tests, full API test suite, Ruff, and the canonical migration baseline gate after the seven missing baseline migration sources are recovered.
