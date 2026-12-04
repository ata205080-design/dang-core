# Phase 237 — Core Table Grants Review

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Audit type: read-only catalog inspection

## Effective privilege findings

Effective CRUD privileges were checked with PostgreSQL `has_table_privilege` for the eleven core relations from Phase 236.

| Principal | Effective CRUD on core relations |
|---|---|
| `anon` | Granted on `conversations`, `messages`, `profiles`, `user_settings`; denied on the other seven |
| `authenticated` | Granted on all eleven |
| `service_role` | Granted on all eleven |

RLS is enabled on all eleven core tables. The inspected policies on these tables target `authenticated`, and no `anon` policy was present in this set. Thus, the four `anon` table grants do not demonstrate anonymous row access under the current policies; however, the grants are unnecessary exposure surface and could become effective if a future anon policy is introduced.

## Decision

Do not apply a blanket revoke yet. The existing application still contains Supabase-authenticated data paths and the exact inventory of all direct table callsites has not been completed. A blanket revoke of `authenticated` would break legitimate existing access until those paths are migrated to reviewed narrow RPCs.

Before the Firebase server-mediated identity boundary becomes authoritative:
1. Inventory every client and server direct table access for the eleven relations.
2. Classify each operation as read/write and its caller identity.
3. Define narrow RPC/repository replacements and tenant membership checks.
4. Add CI tests proving anon and authenticated direct table access is denied where the new boundary requires it.
5. Only then prepare a separately reviewed migration to revoke unnecessary table privileges and grant only explicit RPC execution.

## Gate

**Phase 237 effective privilege inventory: PASS.**
**Privilege hardening migration: DEFERRED pending direct-callsite inventory and compatibility plan.**
**No live privileges were changed.**
