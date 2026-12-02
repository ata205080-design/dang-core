# Legacy applied migration history policy

Status: accepted for the new development lineage; clean-install baseline remains not ready.

## Decision

The seven migration records below are retained only as historical audit metadata. They are not active source files, prerequisites, inputs, or dependencies for new development, tests, clean installs, or future migration planning.

- 20261116100312 — dang_initial_private_schema
- 20261116100324 — dang_security_and_fk_index_hardening
- 20261116185828 — dang_auto_create_profile_on_signup
- 20261126150525 — dang_multitenant_core_v1
- 20261126150631 — dang_rls_hardening_and_fk_delete_scope
- 20261126150925 — dang_rls_tenant_scoping_and_rag_v1
- 20261126151030 — dang_rls_policy_performance_and_fk_indexes

Their recorded execution history in the canonical Supabase migration ledger is preserved for audit only. No application runtime, active migration runner, test bootstrap, or deployment gate may require these seven SQL source files.

## New lineage

The new development lineage must have its own reviewed clean-install baseline and ordered migrations. Its schema must be specified from the currently intended DANG product contract, then independently reviewed for tables, keys, constraints, indexes, functions, triggers, RLS, grants, default privileges, and Storage policies.

The existing reconstructed catalog candidate is not authoritative: it was generated from a live catalog and intentionally omits table grants and ALTER DEFAULT PRIVILEGES. It may be used only as a disposable comparison fixture, never as the new baseline without a complete independent review and replacement.

## Release gate

The new lineage is not ready for deployment until all of the following are true:

1. The authoritative new baseline source is reviewed and tracked.
2. All new migrations apply in timestamp order to a fresh disposable PostgreSQL 17 database.
3. SQL contracts and application tests pass, including tenant isolation, RLS, role/permission boundaries, approval lifecycle, idempotency, durable-run fencing/recovery, knowledge ingestion, billing, and account deletion.
4. The resulting catalog, grants, default privileges, functions, triggers, policies, and indexes are inspected against the intended schema.
5. The strict deployment gate passes.

## Safety

This policy changes repository development metadata only. It does not modify the canonical Supabase project, its migration ledger, schema, data, or deployment state. No production migration is authorized by this document.
