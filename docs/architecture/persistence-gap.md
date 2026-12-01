# Persistence Gap and Migration Plan

The existing DANG database contains the organization-scoped tool and workflow allowlists, but it does not yet contain durable approval requests or per-step execution evidence. The current `agent_runs` table is not a replacement for either.

Before production tool execution, add these persistence capabilities in a separately reviewed database migration:

1. `approval_requests`: organization, run/request, requester, approver, tool key/version, argument fingerprint, status, expiry, decision timestamps, and audit references. Enforce that approver differs from requester and bind the approval to the exact payload.
2. `agent_run_steps`: organization, run, step index, operation, status, bounded input/output metadata, start/end timestamps, retry count, and error code. Enforce unique (organization_id, run_id, step_index).
3. Durable idempotency: unique (organization_id, idempotency_key), payload fingerprint, status, lease/expiry, and serialized terminal response. Reservation must be atomic under concurrent requests.

All tables must have RLS enabled, tenant-scoped policies, least-privilege grants, indexes for their unique constraints and lookup paths, and append-only audit behavior where appropriate.

This is a design and implementation prerequisite, not an applied database change. The live DANG database was inspected read-only and left unchanged.
