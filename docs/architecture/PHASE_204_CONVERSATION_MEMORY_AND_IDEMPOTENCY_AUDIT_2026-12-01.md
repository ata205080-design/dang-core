# Phase 204 — Conversation Memory and Idempotent Messaging Audit

Date: 2026-12-01  
Audited branch: `feature/backend-architecture-alignment`  
Audited source head: `0bdcc4b6d066603ff69ce153ec8103986f4570d9`  
Scope: source-level audit of the two conversation-memory/idempotency migrations and their SQL contract test. No application or database changes were made.

## 1. Executive result

The conversation subsystem uses authenticated-user ownership and active organization membership checks for conversation creation, message append, memory access, and context retrieval. Conversation creation and message append have request-level idempotency. Memory writes use optimistic version checks.

A table-privilege integrity weakness was identified in the receipt tables: authenticated users have direct INSERT privileges, and their RLS insert policies validate ownership of the receipt's conversation but do not validate that `agent_message_receipts.message_id` belongs to that same conversation, user, and organization. The append RPC validates its own inserts, but the table-level grant permits callers to bypass that RPC validation and create a receipt pointing at an unrelated message ID if they know or obtain one. This can poison a request/role idempotency slot and cause a later append retry to return the foreign message identifier. The existing SQL test does not exercise direct receipt insertion or this mismatch.

This is an integrity/identifier-isolation risk, not proof that message content itself is disclosed. The safest correction is to prevent direct authenticated receipt insertion and provide a narrow, validated write path (for example a SECURITY DEFINER RPC with explicit auth checks), or enforce a composite relationship tying the receipt's conversation and message to the same owner/tenant. Do not remove INSERT privilege without replacing the current SECURITY INVOKER function's ability to insert receipts.

## 2. Exact files inspected

- `supabase/migrations/20261126280000_dang_conversation_memory.sql`
- `supabase/migrations/20261126290000_dang_conversation_create_idempotency.sql`
- `supabase/tests/conversation_memory.sql`

## 3. Conversation ownership and memory

- `conversation_memory` is keyed by conversation ID and stores organization, user, bounded summary, positive version, and last-message timestamp.
- Its RLS SELECT/INSERT/UPDATE policies require `user_id = auth.uid()`, active organization membership, and a conversation row whose user and organization match the memory row.
- `create_agent_conversation` requires authenticated identity and active membership, and binds the new conversation to `auth.uid()`.
- `append_agent_message` validates role, request ID, non-empty bounded content, locks the owned conversation row, and performs receipt lookup/insert plus message insertion in one transaction. Reusing the same request/role with different content is rejected.
- `get_agent_conversation_context` verifies conversation owner and tenant, returns the memory summary/version, and returns a bounded recent-message window.
- `save_agent_conversation_memory` validates ownership and summary bounds, creates version 1 only when expected version is zero, and otherwise updates only when the expected version matches. A stale initial insert or stale update returns no new version rather than overwriting current memory.

## 4. Conversation-creation idempotency

The later migration adds `agent_conversation_receipts`, scoped by organization, user, and request ID. It uses a transaction-scoped advisory lock over that identity, stores the title hash and conversation ID, returns the original conversation for a matching retry, and rejects reuse of the same request ID with a different title. The old two-argument creation function is dropped and replaced with the request-ID-aware three-argument function.

The receipt RLS policies restrict rows to the authenticated user and an owned conversation in the same organization. This prevents ordinary cross-user receipt reads/writes through those policies, but does not make the receipt's related message/conversation references internally consistent by itself.

## 5. Confirmed receipt-table integrity gap

### 5.1 Message receipts

The first migration grants `SELECT, INSERT` on `agent_message_receipts` to `authenticated`. Its INSERT policy verifies:

- receipt user equals `auth.uid()`;
- the user is an active member of the supplied organization;
- the receipt conversation belongs to that user and organization.

However, the policy does not verify that `message_id` references a row in `public.messages` with the same `conversation_id` and user. The table has a single-column foreign key from `message_id` to `messages(id)`, not a composite FK that binds the message to the receipt conversation.

The SECURITY INVOKER `append_agent_message` RPC itself inserts a consistent message and receipt, but direct authenticated INSERT is separately allowed by table grant + RLS. A caller can therefore attempt to pre-seed a receipt for their own conversation with a `message_id` belonging to a different conversation. If the caller knows that identifier, the subsequent idempotent append can return that unrelated ID instead of creating the intended message.

### 5.2 Conversation-creation receipts

`agent_conversation_receipts` also grants direct authenticated INSERT. Its policy checks ownership of the referenced conversation and matching organization/user fields, but the direct table path can pre-create or poison a request-ID receipt for a conversation the user already owns. This is bounded to the user's own conversation scope, but it bypasses the intended create RPC's title-hash consistency path.

### 5.3 Recommended correction

Before production use:

1. Remove direct authenticated INSERT on both receipt tables.
2. Replace SECURITY INVOKER receipt writes with a narrow SECURITY DEFINER write path using an empty search_path, fully qualified object references, explicit `auth.uid()` checks, active membership checks, and exact conversation/message binding; alternatively redesign the constraints/policies so direct inserts cannot violate those bindings.
3. For message receipts, enforce that `message_id`, `conversation_id`, `organization_id`, and `user_id` refer to the same message/conversation owner. A composite FK may require adding a suitable unique key to `messages` first; do not assume one exists in the missing baseline source.
4. Add negative SQL tests for direct receipt insertion with a foreign message ID, mismatched organization/user fields, and pre-seeded request IDs.
5. Keep retry behavior atomic and verify same-content replay, changed-content rejection, and concurrent duplicate requests.

No fix was applied in this phase.

## 6. Hashing observation

Both message-content receipts and conversation-title receipts use PostgreSQL `md5()`. This is used for idempotency equality rather than authentication, but MD5 is not collision-resistant. Replace it with SHA-256 (for example a pgcrypto digest contract) in a coordinated migration and test the exact stored format. This is a hardening recommendation, not a demonstrated exploit in the current test fixture.

## 7. Existing SQL test coverage

`supabase/tests/conversation_memory.sql` covers:

- create conversation and replay the same request ID;
- reject same request ID with a different title;
- verify only one conversation is created;
- append a message and replay the same message request;
- reject same message request ID with different content;
- verify duplicate message was not persisted;
- create/update memory with version checks and reject stale initial writes;
- return the expected memory and recent message context;
- reject cross-user conversation context access.

The test does not currently attempt direct inserts into either receipt table, does not verify that a receipt's message belongs to its conversation, and does not exercise concurrent duplicate requests under separate sessions.

## 8. CI and baseline limits

The audited source head `49231707f87093ffb0f494cf9c6a6071fcede0ea` had successful automatic Python Quality run #3910, Squid runtime #1370, and Durable Run PostgreSQL Contract #248. The Python Quality workflow references both conversation migrations and `conversation_memory.sql`; the passing workflow therefore validates these SQL sources against the disposable bootstrap fixture.

This does not prove equivalence with the canonical Supabase schema. The seven authoritative historical baseline SQL sources remain missing. The bootstrap fixture is not a substitute for them. No canonical Supabase query or mutation was performed.

## 9. Phase outcome

- Conversation memory and creation-idempotency source audit: **completed for two named migrations**.
- Associated SQL test source review: **completed**.
- Direct receipt INSERT integrity gap: **confirmed**; correction and negative tests pending.
- MD5-to-SHA-256 hardening: **recommended**.
- Canonical DB verification and production migration: **not performed**.
- Application code, migration SQL, secrets, Render, Redis, and deployment: **unchanged**.

Next order: correct receipt write privileges and relational binding; add regression tests; then audit billing/Google Play and account-deletion migration families. Keep PR #7 open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`. Keep AgentCore disconnected from Durable Run until the seven baseline files and approval-specific durable-resume gates are satisfied.


## Phase 206 follow-up — assistant-role trust boundary

A call-site audit after this report found that the API persisted both user and
assistant messages through the same user-token RPC. The RPC allowed the caller
to choose `role='assistant'`, so an authenticated user could forge assistant
history directly. This was an additional integrity issue not identified in the
initial Phase 204 SQL-only review.

Phase 206 closes this path: the user-token RPC now accepts only user messages;
assistant output is written through a separate service-role-only RPC, and the
API passes the user ID from verified server-side identity. The complete
migration/test and Python CI sequence passed. See
`PHASE_206_TRUSTED_ASSISTANT_MESSAGE_WRITE_BOUNDARY_2026-12-01.md`.
