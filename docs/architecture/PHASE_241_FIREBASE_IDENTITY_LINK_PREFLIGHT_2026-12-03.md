# Phase 241 — Firebase Identity Link Preflight

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Audit type: read-only aggregate queries against the canonical Supabase project

## Auth provider inventory

The canonical Auth catalog currently reports:
- 2 rows in `auth.users`.
- 2 rows in `auth.identities`.
- Both Auth identities use provider `email`.
- 0 Auth identities have a Firebase provider.
- Both existing Auth users have confirmed email addresses.

No emails, UIDs, or other personal values were selected or recorded in this audit.

## Application data footprint

Aggregate row counts:
- Organizations: 1
- Organization memberships: 1
- Profiles: 2
- Conversations: 0
- Messages: 0
- Knowledge documents: 0
- Agent runs: 0
- Audit events: 0

The one existing membership has status `active`; the one organization has status `active`.

## Migration consequence

There is currently no Firebase provider identity evidence in `auth.identities` that can be used to map existing Supabase UUID users to Firebase UIDs. The confirmed email addresses are not sufficient proof for an automatic account link and must not be used to infer Firebase identity.

Before backfill:
1. Define an explicit authenticated account-linking flow that proves control of both the existing Supabase account and the Firebase account.
2. Record a unique mapping only after both identities are verified.
3. Reject ambiguous or conflicting links.
4. Preserve unmapped legacy UUID rows and keep them inaccessible to the Firebase principal until linking completes.
5. Produce a reviewed mapping-coverage report without exposing email or raw UID values.

Because the current data footprint is small, the migration can be rehearsed against a disposable database with synthetic test identities, but no live identity rows should be changed until the account-linking process and rollback are approved.

## Gate

**Phase 241 identity-link evidence inventory: PASS.**
**Automatic UUID-to-Firebase-UID mapping: NOT JUSTIFIED / BLOCKED.**
**Account-linking flow: NOT IMPLEMENTED.**
**No live data or schema changes were made.**
