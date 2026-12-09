# Phase 182 — Map-Plan Audit Subsystem, First Runtime Slice

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Map-plan alignment

This phase implements the first real missing capability under the exact `apps/api/src/dang/audit/` tree in `map.plan`. It does not create placeholder files or relocate existing working modules.

Implemented:
- `dang.audit.events`: typed tenant-scoped event contract, explicit event/outcome/target allowlists, safe metadata keys, scalar-only bounded values, and rejection of raw prompts, credentials, provider payloads, and arbitrary free text.
- `dang.audit.logger`: shared writer with explicit required and best-effort persistence semantics.
- `dang.integrations.supabase_rest.SupabaseRestClient.insert_audit_event`: fixed-table append method using only the server credential; it has no user-token argument.
- `RuntimeDependencies.audit_writer`: one writer instance attached to the shared FastAPI runtime and compatibility application state.
- Agent API event production: prompt-security block/unavailable events are mandatory; a failed mandatory audit write returns 503 and does not proceed as if the audit succeeded. Agent run outcomes are recorded as best-effort operational evidence. Awaiting approval is represented separately from a denied run.

Database boundary:
- Added `20261208110000_dang_audit_writer_boundary.sql`.
- Authenticated, anonymous, and public roles cannot insert, update, delete, or truncate audit history.
- The service role receives INSERT only; UPDATE, DELETE, and TRUNCATE are revoked from it.
- Existing tenant-role SELECT policy is retained.
- The migration is source-controlled only and has not been applied to the live Supabase project.

## Regression evidence

On commit `000a09ecd416d1893f7d9701e654bc3bf6b4668d`:
- Python test suite: **917 passed**, 2 warnings.
- Ruff: **All checks passed**.
- Baseline replay: **success**.
- Squid runtime workflow: queued at the time of this document; not yet claimed as passing.

Added tests cover:
- audit event allowlisting and rejection of unsafe/free-text details;
- required versus best-effort persistence behavior;
- fixed server-only REST endpoint and credential boundary;
- append-only SQL grants;
- shared FastAPI runtime wiring;
- mandatory security-event persistence and fail-closed behavior.

## Remaining work within map.plan

This is a first connected audit slice, not completion of the full audit subsystem. Continue integrating the same writer into:
1. tool dispatch and approval request/decision outcomes;
2. Billing and Google Play lifecycle outcomes;
3. Privacy/account-deletion administrative outcomes;
4. organization permission/configuration changes;
5. run and harness lifecycle events where they represent durable accountability rather than duplicate telemetry.

Do not create a second audit store or grant client-side write access. For each integration, define whether the event is mandatory or best-effort and add failure-policy tests.

## Safety

No live migration, production audit write, secret change, worker activation, deployment, or PR merge was performed.
