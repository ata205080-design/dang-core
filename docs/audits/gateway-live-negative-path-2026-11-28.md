# Gateway live negative-path evidence — 2026-11-28

## Scope

Read-only verification of the canonical Supabase membership schema and manual negative-path execution of the live n8n Central Agent draft. No Supabase writes, Cloudflare deployment, n8n activation, or business operation was performed.

## Supabase membership contract

Project: `xxcofgrqofonjqrckkze`

Live catalog inspection confirmed:

- `public.organization_members` contains `organization_id uuid NOT NULL`, `user_id uuid NOT NULL`, `role text NOT NULL`, `status text NOT NULL`, and nullable `department_id uuid`.
- Unique index: `organization_members_organization_id_user_id_key` on `(organization_id, user_id)`.
- SELECT RLS policy allows a user to read their own membership row using `user_id = auth.uid()`; organization administrators/managers also have scoped access.
- The Worker lookup filters by both organization and authenticated user, requests at most two rows, and requires exactly one active membership.

This confirms the Worker lookup's table/column names and uniqueness assumptions against the live catalog. It does not prove a successful authenticated PostgREST request; no user token was used.

## n8n manual negative-path tests

Workflow: `M7cQ53bNKkUCEHto` — DANG Central Execution Agent

### Execution 125 — malformed envelope

- Mode: manual
- Input: empty POST body
- Result: success (workflow completed)
- Last node: `DANG Reject Unverified Gateway`
- Response: `BLOCKED / INVALID_ENVELOPE`
- `businessOperationExecuted: false`
- Cloudflare verifier and orchestration node were not executed.

### Execution 126 — syntactically valid but forged proof

- Mode: manual
- Input: valid envelope shape with fabricated HMAC signature and identity claims
- Cloudflare verifier response: HTTP 404 `not_found`
- n8n mapped result: `GATEWAY_HTTP_404`
- Final response: `BLOCKED`
- Security context reset to unverified/null identity
- Last node: `DANG Reject Unverified Gateway`
- `businessOperationExecuted: false`
- `DANG Execute WF-040 Orchestrator` was not reached.

This demonstrates fail-closed behavior when the live Cloudflare Worker does not expose the new verification route. It does not demonstrate successful HMAC verification.

## Outstanding blockers

1. The deployed Worker is still an older version; `POST /v1/gateway/verify` is absent from the live deployment.
2. Live Worker settings do not yet include the new Durable Object binding and required Supabase variables.
3. GitHub Actions for the current PR head failed before any step started (runner id 0 / no step data). CI has not validated the latest branch code.
4. The n8n workflow remains inactive. The test webhook path is not a permanent endpoint when the workflow is inactive.
5. The HMAC signing secret and n8n Header Auth credential value/name have not been compared out-of-band.

## Safety boundary

No deployment, activation, merge, or canonical database mutation was performed. Do not treat this report as a production-readiness approval.


## Follow-up repository integrity work

After reviewing the Worker source, a packaging defect was found: `worker.js` imports the Cloudflare-compatible Postgres adapter at `src/cf.js`, but the adapter and its 14 supporting local modules were present only inside the historical multipart bundle capture, not as deployable source files.

The 15 runtime modules under `deploy/cloudflare/test-gateway/src/` have now been restored as individual tracked files from that captured bundle. A repository test was added to verify that the Worker and its local source modules have no unresolved relative imports. The import graph was independently checked against the restored files and reported zero missing relative imports.

This is source-integrity verification only. The Worker has not been built with Wrangler, deployed, or exercised against the live Cloudflare Durable Object runtime.

## Latest CI status

The latest branch head at the time of this update is `3ce04577a145f0ac34deb193c7378d92eaa42103`. GitHub Actions run `46183417466` failed before exposing any job steps (`steps: null`). No test result can be inferred from that run.
