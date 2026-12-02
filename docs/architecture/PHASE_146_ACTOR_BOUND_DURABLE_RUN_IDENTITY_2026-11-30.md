# Phase 146 — Actor-Bound Durable Run Identity

Date: 2026-11-30
Status: **IMPLEMENTED IN FEATURE BRANCH — CI AND DATABASE REPLAY NOT YET VERIFIED**

## Scope

This phase adds the missing persistence adapter boundary for durable run creation without enabling it in AgentCore or changing the canonical Supabase project.

## Changes

- Adds nullable, versioned SHA-256 request fingerprint metadata to `public.agent_runs`; legacy rows remain readable and are not silently assigned a fingerprint.
- Adds `create_or_get_agent_run`, an atomic tenant/request-key RPC.
- The RPC validates that the supplied actor is an active member of the organization even though the caller uses a trusted server credential.
- Same actor + same request ID + same fingerprint returns the original run. Different actor or changed fingerprint returns `conflict`. A non-member returns `forbidden`.
- Adds a server-side `SupabaseExecutionPersistence` method and a `SupabaseDurableRunStore` adapter for the existing domain coordinator.
- Adds mocked PostgREST contract tests and disposable PostgreSQL SQL regression tests.

## Security properties

- Raw prompts are not stored in the fingerprint column.
- The request fingerprint is versioned and format-checked.
- The actor identity is bound to `agent_runs.user_id`.
- The RPC is executable only by `service_role`; it independently validates active membership.
- The migration is additive and does not change existing request identifiers or statuses.
- The new adapter is not wired into AgentCore; existing runtime behavior is unchanged.

## Validation

- Python tests and SQL tests have been added.
- GitHub Actions runner provisioning has failed before exposing any job steps on the latest recorded attempts. No test execution or pass is claimed.
- The SQL migration is only included in the feature branch and CI disposable-database sequence. It has not been applied to the canonical Supabase project.

## Remaining gates

1. Obtain a runner-backed successful Ruff and pytest run.
2. Replay this migration and the relevant run-step/lease migrations on disposable PostgreSQL.
3. Verify concurrent duplicate creation with independent database sessions.
4. Review function grants, RLS, legacy-row conflict behavior, and request-key semantics.
5. Only then consider feature-flagged AgentCore integration.
