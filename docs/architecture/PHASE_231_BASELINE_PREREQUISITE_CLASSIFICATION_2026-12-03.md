# Phase 231 — Baseline Prerequisite Classification

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`

## Scope

Classify the heuristic relation candidates emitted by Phase 230 across all 53 active timestamped feature migrations. This is a source-level dependency classification only; it is not a live schema inventory and does not authorize creation or application of a deployment baseline.

## Classification result

The initial 18 candidates were separated into three groups:

### Platform-managed relation references (5)

- `auth.users`
- `information_schema.columns`
- `pg_catalog.pg_attribute`
- `storage.buckets`
- `storage.objects`

These must be provisioned by the supported Supabase/PostgreSQL platform environment. They are dependencies to validate in a fresh test environment, not application-owned baseline tables to recreate blindly.

### Non-relation scanner artifacts (2)

- `auth.uid` — function reference, not a relation.
- `public.public` — parser artifact, not an application table.

The scanner excludes these from the application prerequisite list.

### Application baseline prerequisite candidates (11)

| Relation | Source evidence in active migrations | Classification |
|---|---|---|
| `public.agent_runs` | Altered, referenced by composite foreign keys, and used by durable-run identity/recovery SQL | Required existing application table |
| `public.agents` | Account-deletion resource adapter reads and updates creator ownership | Required by current deletion adapter contract |
| `public.audit_events` | Account-deletion resource adapter reads and redacts actor ownership | Required by current deletion adapter contract |
| `public.conversations` | Conversation memory, idempotency, receipt integrity and account-deletion SQL | Required existing application table |
| `public.knowledge_chunks` | Knowledge retrieval and ingestion lifecycle SQL | Required existing application table |
| `public.knowledge_documents` | Knowledge ingestion, retrieval, lifecycle and deletion SQL | Required existing application table |
| `public.messages` | Conversation receipts, message persistence and memory retrieval SQL | Required existing application table |
| `public.organization_members` | Membership checks, durable-run actor binding and account-deletion ownership checks | Required existing application table |
| `public.organizations` | Organization foreign keys, ownership checks and tenant-scoped persistence | Required existing application table |
| `public.profiles` | Account-deletion profile resource read/delete operations | Required by current deletion adapter contract |
| `public.user_settings` | Account-deletion user-settings resource read/delete operations | Required by current deletion adapter contract |

The phrase "required existing application table" means the active feature SQL assumes the relation is present before the feature migration that uses it. It does not assert that a new baseline has been approved or that every optional product module is enabled.

## Scanner correction

The dependency scanner now reports platform-managed references, non-relation artifacts and application prerequisite candidates separately. It also retains migration-source provenance for each application prerequisite candidate.

The fixture test now asserts that `auth.users` is a platform-managed prerequisite rather than an application baseline table. A first run exposed one stale assertion that still expected `auth.users` in the application candidate set; that test expectation was corrected. No production SQL or live database was changed.

## Remaining verification required before authoring baseline SQL

1. Confirm the exact columns, types, defaults, constraints, indexes and ownership of the 11 application prerequisite tables from an authoritative schema snapshot.
2. Confirm which of `agents`, `audit_events`, `profiles` and `user_settings` are mandatory in the target product configuration versus optional resources that require guarded adapters.
3. Inventory enum/domain/composite types, sequences, views, triggers, policies, functions, grants and `ALTER DEFAULT PRIVILEGES`; the relation scanner does not cover these completely.
4. Verify Supabase Auth and Storage provisioning assumptions in a disposable Supabase-compatible environment.
5. Preserve the seven legacy migration records as audit-only; do not reconstruct their SQL.
6. Only after independent review, assemble a separate authoritative bootstrap artifact and replay it with all 53 ordered feature migrations on a fresh disposable PostgreSQL 17 environment.

## Safety and gate

- No live Supabase project was accessed or changed.
- No migration was applied to any live database.
- No baseline SQL was authored or marked authoritative.
- No deployment or PR merge occurred.

## CI evidence

All three required workflows passed on commit `e51b32512e61d1b82150f692ec37102274d15223`:
- Python Quality: 1,187 tests passed; Ruff passed; 85 SQL contract tests passed.
- Google Play RTDN Ordering SQL: success.
- Squid Egress Proxy Runtime: success.

**Phase 231 source classification and CI gate: PASS.**
**Authoritative clean-install baseline: NOT READY.**
