# Phase 183 — Shared Audit Writer Foundation and Agent Security Events

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Implemented foundation

- Added `dang.audit.events` with typed outcomes, allowlisted event types/target types/detail keys, bounded scalar values, and a 2 KiB detail limit.
- Added `AuditEventWriter` with explicit required vs best-effort persistence semantics.
- Added `SupabaseRestClient.insert_audit_event`, a fixed-table server-credential-only insert method. It has no user access-token argument and rejects extra record fields.
- Wired one writer into the shared `RuntimeDependencies` graph and retained the same application-state alias for compatibility.
- Added migration `20261208110000_dang_audit_writer_boundary.sql`: authenticated users remain read-only; only service_role can append; update/delete/truncate are revoked, including from service_role.
- The Agent API records one best-effort lifecycle event per run: completed, in-progress, awaiting-approval, blocked, or failed. The event includes only bounded request/run IDs, status, and safe error code metadata.
- Prompt-security block and classifier-unavailable events are mandatory audit records. If durable audit persistence fails, the request remains blocked and the API returns 503 rather than silently proceeding without the required security record.
- Approval decisions now append a metadata-only `approval.decided` event inside the same SQL transaction, including expiry; free-text decision reasons are deliberately excluded.
- No prompt, raw tool arguments, provider response, credential, or free-text reason is included in audit details.

## Tests added

- Event allowlist and target validation.
- Rejection of raw prompts, credentials, provider responses, unknown keys, free text, and oversized values.
- Required vs best-effort persistence failure behavior, including invalid event contracts.
- Fixed-table PostgREST insert uses the server credential and does not accept a user-token override.
- SQL grant contract preserves authenticated read-only access and service-role append-only writes.
- Agent API verifies mandatory audit behavior for security block and classifier outage.

## Remaining audit coverage

This is the foundation, not the finished audit subsystem. The current branch has not yet routed every domain through the writer. Follow-up integration remains for:
- approval request creation (decision outcomes are now transactional);
- tool dispatch and external side-effect outcomes;
- billing and Google Play lifecycle changes;
- account-deletion request/finalization outcomes;
- organization membership/permission changes.

Where the source operation already uses a transactional SQL RPC, prefer writing its audit row in the same SQL transaction rather than emitting a separate best-effort API event. This prevents a committed privileged action from losing its audit record.

## Verification

- Full Python suite: **921 passed**, 2 warnings.
- Ruff: all checks passed.
- Baseline replay: success.
- Squid egress proxy runtime: success.
- Verified code commit: `da7d15bbe1fbbe891cc745cc518e61793102760b`.

## Safety

The migration is committed only to the unmerged PR branch. It has not been applied to any live Supabase project. No audit data, secrets, worker state, deployment, or merge was changed.
