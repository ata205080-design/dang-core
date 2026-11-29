# Phase 55 — Canonical Baseline Source Recovery Audit

## Status: exact historical source not recovered; release remains blocked

### Scope

Read-only inspection of all repository branches, pull-request refs, commit history for the seven manifest paths, baseline artifacts, and the existing Supabase migration provenance records. No SQL, database, workflow, or production resource was changed.

### Results

1. The repository currently exposes 12 branches. Recursive tree inspection of every branch found none of the seven canonical baseline SQL files.
2. All four pull requests and their head branches were inspected. The baseline SQL files are absent from those repository trees as well.
3. GitHub commit-history queries for each of the seven exact migration paths returned zero commits. The files are not merely missing from the current branch; no matching path history is present in this repository.
4. The live migration ledger records seven applied migration versions and names, but it does not contain the historical SQL bodies.
5. `supabase/baseline/catalog-snapshot-2026-11-28.json` is explicitly a read-only catalog snapshot. It contains catalog metadata, not historical migration source.
6. `supabase/baseline/generated-candidate-2026-11-28.sql` is explicitly labelled as a generated schema candidate derived from that snapshot. It omits selected grants/default privileges pending security review and is not an exact historical migration. It must remain a disposable test fixture only, not be renamed or copied into the seven historical migration slots.
7. `tests/sql/bootstrap_knowledge_schema.sql` and `supabase/tests/baseline_bootstrap.sql` are reduced test bootstraps, not canonical baseline replacements.

### Exact missing source paths

- `supabase/migrations/20261116100312_dang_initial_private_schema.sql`
- `supabase/migrations/20261116100324_dang_security_and_fk_index_hardening.sql`
- `supabase/migrations/20261116185828_dang_auto_create_profile_on_signup.sql`
- `supabase/migrations/20261126150525_dang_multitenant_core_v1.sql`
- `supabase/migrations/20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `supabase/migrations/20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `supabase/migrations/20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

### Recovery conclusion

Repository-local recovery is exhausted for the seven exact paths. Further recovery requires an external authoritative source, such as:

- the original developer machine or a trusted archive containing the original `supabase/migrations` directory;
- a verified pre-loss Git clone, remote, or bundle;
- a deployment/release artifact that contains the original migration files;
- an independently retained backup with provenance and checksums.

A schema dump or catalog snapshot may support a separately approved new-baseline process, but cannot prove historical migration intent or recreate the original migration files.

### Safe next action

Request the original migration directory/archive or verified backup. Before adding any recovered file, compare its timestamp/name to the manifest, preserve its original bytes, record SHA-256 and source provenance, and compare the replayed result against the canonical catalog on a disposable database.

Do not run `supabase db pull`, `migration repair`, `db push`, or any migration command against the canonical project as a substitute for source recovery. Supabase documents that migration tracking records applied versions separately from the Git-tracked SQL files; a schema pull creates a new schema snapshot migration rather than recovering the original historical SQL. See the official [migration deployment guide](https://supabase.com/docs/guides/deployment/database-migrations) and [CLI migration reference](https://supabase.com/docs/reference/cli/introduction).

### Safety boundary

- No canonical Supabase schema, data, or migration ledger was changed.
- No n8n workflow was activated or modified.
- No Cloudflare configuration, secret, scheduler, or deployment was changed.
- No baseline SQL was synthesized or copied from the generated candidate.
- CI and tests were not run in this phase.
- The strict release gate remains intact.
