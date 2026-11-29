# Phase 95 — Approval Continuation Tenant Fence Regression

Date: 2026-11-29

## Scope

Close the regression-test gap for the route-level tenant identity fence added in Phase 94. This phase changes tests and documentation only.

## Verified behavior

The `POST /v1/approvals/{approval_id}/continue` route authenticates the bearer token through the configured identity provider. Before creating a trusted execution context or invoking `AgentCore.resume_approved`, it compares the organization ID returned by the identity provider with the organization ID in the request body.

A mismatch returns HTTP 403. The route does not call the Agent Core continuation method.

## Change

Added `test_approval_continuation_rejects_identity_provider_organization_mismatch` to `tests/test_approval_api.py`.

The regression test uses an identity-provider fake that returns a different organization from the requested organization and asserts:

- HTTP 403 is returned.
- The identity provider receives the bearer token and requested organization.
- `AgentCore.resume_approved` is never called.

This complements the Phase 94 Agent Run endpoint regression test and covers both routes that consume `AuthenticatedOrganizationUser`.

## Validation status

- GitHub file update completed and fetched back from the safe integration branch.
- Test execution is **not confirmed**. The recent GitHub Actions runs in this repository have returned failed job summaries without usable step/log details; no claim is made that this test or the suite passed.
- No database, migration, Supabase, Neon, Storage, n8n workflow, Cloudflare, billing, secret, production deployment, default branch, or PR merge was changed.

## Remaining blockers

- Recover the seven exact canonical baseline migration sources before any database reconciliation or durable AgentRun persistence wiring.
- Restore observable CI execution logs before treating test results as verified.
- Keep API/MCP runtime disabled until the existing connector gateway, secret resolution, tenant authorization, and transport security contracts are implemented and tested.
