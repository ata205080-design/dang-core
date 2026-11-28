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
