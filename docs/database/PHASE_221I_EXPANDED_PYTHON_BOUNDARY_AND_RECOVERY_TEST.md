# Phase 221-I — Expanded Python Runtime Boundary Scan and Recovery RPC Test

Date: 2026-12-02  
Repository: ata205080-design/dang-core  
Branch: feature/backend-architecture-alignment

## Scope and coverage

The API source tree currently contains 135 Python files. The earlier focused adapter/API review covered 31 high-value modules. This phase expanded static inspection to another 29 distinct source modules, bringing focused review coverage to **60 of 135 files**.

The additional review focused on:
- tool API and MCP adapters,
- tool dispatch, approval API and operation workers,
- recovery candidate discovery and recovery worker pipeline,
- Celery entrypoints,
- knowledge ingestion/runtime entrypoints,
- tenant/permission helpers and migration-baseline guard module,
- Google Play provider and RTDN integration edges.

This is not yet a claim that the full 135-file tree has been exhaustively audited.

## Findings

### 1. Recovery candidate RPC is a privileged cross-tenant batch boundary

SupabaseRecoveryCandidateSource invokes list_recoverable_agent_runs(p_limit) without an organization filter. This is intentional for the service-side recovery batch: the SQL function returns only organization_id and run_id, is SECURITY DEFINER, uses an empty fixed search_path, bounds the limit to 1–100, and grants EXECUTE only to service_role after revoking PUBLIC, anon and authenticated.

The worker pipeline must continue to carry the returned organization ID into all subsequent lease, identity, run and operation calls. This boundary is privileged and needs an executable contract test, not only Python fakes.

### 2. New PostgreSQL 17 recovery candidate test

Added supabase/tests/durable_run_recovery_candidates.sql and wired it into .github/workflows/durable-run-postgres.yml immediately after applying the recovery-candidate migration.

The SQL test asserts:
- service_role can execute the RPC;
- anon, authenticated and PUBLIC cannot execute it;
- queued runs without a lease are returned;
- running runs with expired leases are returned;
- runs with active leases are excluded;
- terminal runs are excluded;
- ordering and the requested limit are honored;
- invalid zero limit is rejected.

Fixtures span two organizations and the test rolls back all inserted data.

### 3. Remote tool adapter boundaries

Static inspection confirms the API and MCP executors:
- select preconfigured targets by (organization_id, target_ref);
- validate request contract and bounded payload sizes;
- disable redirects and environment-derived proxy settings;
- use the configured controlled proxy;
- reject DNS results containing non-public IP addresses;
- restrict MCP tools to explicit per-target tool bindings.

The source itself correctly notes that DNS pre-check alone cannot prevent a rebinding race. Production enforcement therefore still depends on the network egress proxy and runtime isolation, not only Python checks.

### 4. No new direct REST bypass identified in the expanded sample

Within the newly inspected modules, the recovery candidate RPC is the additional privileged database entrypoint found. Other reviewed files largely orchestrate existing persistence adapters or call remote tool targets; no separate direct Supabase REST path was identified in this sample.

This is a scoped finding, not a global absence claim.

## Automatic CI

The commit that added the recovery SQL test and workflow step is:

a7e38739b8421fa905e748599b745114a8699391

Automatic push workflows were observed starting for:
- Durable Run PostgreSQL Contract,
- Python Quality,
- Google Play RTDN Ordering SQL,
- Squid Egress Proxy Runtime.

At report creation, these runs had not all completed. The new recovery SQL test has therefore been committed and scheduled in the PostgreSQL 17 workflow, but its runtime result is **pending**.

## Remaining Phase 221 gates

1. Inspect automatic CI logs and resolve any failure in the new SQL test.
2. Continue the remaining 75 API source files, prioritizing provider, runtime factory, security, configuration, planner and application lifecycle modules.
3. Complete callsite-to-final-SQL signature/argument comparison, including overloads and dynamic dispatch.
4. Verify effective grants, function ownership, RLS and trigger semantics from a PostgreSQL 17 catalog.
5. Establish extension versions/schema placement and finish the full ordered disposable replay.
6. Keep baseline, merge, production migration and deployment gates closed until all evidence is complete.

No canonical Supabase project was contacted. No production migration, deployment, merge or worker activation occurred.
