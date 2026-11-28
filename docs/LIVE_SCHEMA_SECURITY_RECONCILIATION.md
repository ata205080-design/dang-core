# DANG Live Schema and Security Reconciliation

Captured: 2026-11-28
Source: read-only Supabase catalog inspection and Supabase advisors
Target: canonical DANG Supabase project
Data rows: all 14 public tables reported zero rows at inspection time

## Catalog snapshot

Machine-readable catalog snapshot:
- `supabase/baseline/catalog-snapshot-2026-11-28.json`

Captured objects:
- 14 public tables and their columns, defaults, nullability and RLS flags
- 75 constraints
- 48 indexes
- 48 RLS policies
- 10 triggers
- 4 public functions
- 6 installed extensions
- seven migration-history entries

This is a live catalog snapshot for reconciliation. It is not the original SQL migration history and is not a complete portable database backup. It does not include auth users, secrets, storage objects, Edge Function source, project settings, or customer data.

## Findings requiring design review

### 1. Provider policy is broader than the approved Google-only runtime direction

The current `public.agents.model_provider` check constraint permits:
- managed
- openai-compatible
- ollama
- gemini
- custom

The approved DANG direction is Google APIs as the active model provider. The schema constraint therefore permits configurations that the current product direction does not intend to activate. Do not remove historical values or alter this constraint until application code, existing rows, and migration history are reviewed together.

### 2. Organization locale is currently constrained

`organizations.default_locale` currently permits `fa`, `en`, and `ar`. This field appears to represent an organization's default UI locale. It must not be treated as the supported-language list for documents, prompts, embeddings, or RAG. Dynamic document-language handling should be independent of this field. A later schema change may be appropriate if the product requires arbitrary BCP-47 locale identifiers for organization defaults.

### 3. Security advisor warnings

Current Supabase security advisor findings:
- One authenticated-executable SECURITY DEFINER function: `public.create_organization(p_name text, p_slug text)`.
- Leaked-password protection is disabled in Auth.

These are warnings, not proof of an exploitable vulnerability. Review the function's intended caller, grants, ownership, search_path, and tenant checks before changing permissions. Enable leaked-password protection through the Auth project settings after an explicit operational decision.

### 4. Performance advisor

The advisor reports 22 unused indexes. The project has no workload history sufficient to justify removing them. Keep them until representative query traffic exists and each index's purpose is reviewed.

## Worker and database authority mismatch

The Cloudflare test Worker currently:
- validates JWTs against a hardcoded Neon Auth issuer/JWKS endpoint;
- uses a Hyperdrive binding labelled for the test database;
- sends requests to an n8n `webhook-test` endpoint;
- constructs a security context with an empty roles array and null department ID.

The canonical DANG data platform is Supabase. The Worker is therefore a test prototype, not a production-compatible gateway. It must not be promoted until JWT issuer, tenant membership/RBAC lookup, canonical database target, replay protection, and n8n production webhook semantics are reconciled and tested end to end.

## Safe next actions

1. Recover authentic historical migration source if possible.
2. Reconcile the live catalog snapshot with app SQL and current migration files.
3. Design a separate additive migration for any future provider/locale policy changes; test it on a disposable database first.
4. Review the SECURITY DEFINER function and Auth password protection.
5. Keep index removal deferred until workload evidence exists.
6. Rebuild the gateway against canonical Supabase Auth and tenant RBAC before production use.

No production settings, schema, data, or Worker deployment were changed by this inspection.


## Snapshot coverage extension
The catalog snapshot was extended with 132 column metadata records, 322 table privilege grant records, and per-table RLS enabled/forced flags. The live project reports no user-defined public enums or public sequences. This remains metadata-only and does not include full role definitions, default privileges, Auth configuration, Storage, Edge Functions, or project-level settings.


## Historical migration source recovery result

A recursive Git tree scan was run against the current development head, its PR base branch, and `main`. None of the seven migration filenames recorded in the canonical Supabase migration history exists anywhere in those three repository trees. The canonical Supabase migration ledger independently confirms exactly those seven versions.

The repository does contain later migration files beginning at `20261126180000`, but those are later additive changes and cannot reconstruct the missing initial schema/security/tenant migrations. Do not reorder or relabel them to fill the gap.

Next recovery options, in order:
1. Locate the original migration source in the original development workspace or a verified backup.
2. If unavailable, generate a new baseline from the live catalog using reviewed DDL, explicitly marked as a newly generated baseline and tested against a clean disposable PostgreSQL/Supabase-compatible environment.
3. Keep the historical migration ledger as historical evidence; do not invent source SQL or claim a clean historical replay.


## Generated baseline candidate and privilege boundary
A candidate DDL file was generated at `supabase/baseline/generated-candidate-2026-11-28.sql` from the live catalog snapshot. It creates the 14 public tables, constraints, standalone indexes, public/private functions, triggers, RLS policies, and schema grants. It is not the seven missing historical migrations.

The candidate deliberately omits table grants and ALTER DEFAULT PRIVILEGES. The live catalog shows broad privileges, including TRUNCATE for anon/authenticated across public tables and broad default ACLs. These grants must be redesigned under least privilege rather than blindly replayed. The candidate also requires Supabase-managed roles, auth schema/uid(), and compatible extensions.

A CI-only bootstrap at `supabase/tests/baseline_bootstrap.sql` provides a disposable mock auth schema and roles. CI now attempts a clean isolated PostgreSQL restore and asserts expected table, policy, and trigger counts. Passing this test will prove only the candidate's structural compatibility with that test harness, not a production Supabase restore.


## Latest live advisor and privilege verification (2026-11-28 14:08 UTC)

### Security advisor
- `public.create_organization(text,text)` is a SECURITY DEFINER function callable by `authenticated` and `service_role`, but not `anon`.
- Its current definition checks `auth.uid()`, uses a fixed `search_path = pg_catalog, public`, and writes the new organization plus owner membership. The advisor warning therefore requires an intentionality review; do not revoke it blindly because this may be the intended organization-creation RPC.
- Supabase Auth leaked-password protection is reported disabled. Enablement is a project Auth setting, not a SQL migration; it was not changed.

### TRUNCATE privilege verification
The live project still reports TRUNCATE grants:
- `anon`: 4 public tables (`conversations`, `messages`, `profiles`, `user_settings`)
- `authenticated`: 14 public tables
- `service_role`: 14 public tables

TRUNCATE bypasses row-level security. The source migration `20261128134000_dang_revoke_client_truncate_privileges.sql` revokes it from `PUBLIC`, `anon`, and `authenticated`, including future table defaults. It passed in the isolated CI migration test but has not been applied to the canonical project.

### Performance advisor
The live advisor reports 22 unused indexes. This is informational because the project currently has insufficient representative workload history. Do not remove these indexes solely on this warning; measure query patterns after real traffic exists.


## Google-only provider and dynamic locale migration status

The live catalog snapshot still reflects the pre-migration constraints:
- `agents.model_provider` currently accepts legacy values including `openai-compatible`, `ollama`, and `custom`.
- `organizations.default_locale` currently has the older fixed-list constraint.

The source-only migration `20261128125959_dang_knowledge_ingestion_completion.sql` changes the provider constraint to `managed` or `gemini`, and changes organization locale to `auto` by default with a BCP-47-style locale format rather than a fixed language list. The migration and its contract test passed against the generated disposable baseline in CI; the migration has not been applied to canonical Supabase. Therefore the live project has not yet reached the Google-only/dynamic-locale schema policy.


## Refreshed Supabase advisors — 2026-11-28

The live advisor check currently reports two security warnings:
1. `public.create_organization(text,text)` is SECURITY DEFINER and executable by authenticated/service_role, but not anon. Its fixed `search_path = pg_catalog, public` and explicit `auth.uid() IS NOT NULL` guard were re-verified. This appears to be an intentional authenticated organization-creation RPC; retain it only with the current auth check and narrow grants.
2. Leaked-password protection is disabled in Supabase Auth. This remains a dashboard-level security setting requiring explicit approval to change.

The performance advisor reports 22 unused indexes. No index was dropped: the project currently has no meaningful production workload evidence, and several indexes support expected future tenant/RAG queries. Reassess after representative traffic is collected.
