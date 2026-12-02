# Phase 206 — Trusted Assistant Message Write Boundary

Date: 2026-12-01  
Implementation branch: `feature/backend-architecture-alignment`  
Validated source commit: `5480329c25f3d363eb1cc019d7beca14f2f689e3`

## 1. Finding

The call-site audit confirmed that `apps/api/src/dang/api/v1/agents.py` wrote both user and assistant messages through `SupabaseConversationStore.append_message`, passing the same end-user access token. The RPC accepted both `user` and `assistant` roles and was executable by `authenticated` users.

Therefore an authenticated caller could invoke the public user-token RPC directly and submit a message labelled `assistant`. This was a message-integrity/trust-boundary weakness: untrusted user input could be persisted as trusted assistant history and later included in conversation context.

## 2. Database remediation

Added migration:

`supabase/migrations/20261201100000_dang_conversation_assistant_trust_boundary.sql`

It:

- Restricts `append_agent_message` to `p_role = 'user'`; other roles fail closed.
- Adds `append_agent_assistant_message`, a SECURITY DEFINER RPC with an empty search_path.
- Requires `auth.role() = 'service_role'` for the assistant RPC.
- Requires the supplied user to own the target conversation and remain an active member of the organization.
- Preserves assistant-message idempotency by request ID and content hash.
- Revokes execute from public, anon, and authenticated; grants execute only to service_role.
- Keeps the user-message RPC available to authenticated callers.

## 3. Python/API remediation

- `SupabaseConversationStore.append_message` now accepts only the `user` role.
- Added `append_assistant_message`, which calls the trusted RPC without a caller token. `SupabaseRestClient` then uses its server-held service-role bearer.
- The API now passes `identity.user_id`, obtained from the verified identity provider, to the trusted assistant write method.
- Assistant output is no longer persisted through the user-token RPC.
- The service-role function independently checks that the supplied user ID owns the conversation and is still an active organization member; the model does not choose this identity.

## 4. Regression tests

Updated `supabase/tests/conversation_memory.sql` to verify:

- authenticated user cannot append a message with role assistant;
- authenticated user cannot execute the service-only assistant RPC;
- service_role can append assistant output;
- identical assistant request replay returns the same message ID;
- changed response content under the same request ID is rejected;
- receipt cross-owner and direct-insert protections remain active.

Updated Python tests to verify:

- assistant persistence uses the service-role/default server bearer, not the user access token;
- the API passes the verified identity's user ID to the assistant writer;
- the user-token append API remains user-role-only.

## 5. CI validation

On validated source commit `5480329c25f3d363eb1cc019d7beca14f2f689e3`:

- Python Quality #3955 — **success**; Python tests, lint, complete checked-in PostgreSQL migration/test sequence, including both conversation security migrations and the updated SQL test.
- Python Quality #3956 — **success** (second automatic event for the same source commit).
- Durable Run PostgreSQL Contract #276 — **success**.
- Squid Egress Proxy Runtime #1416 — **success**.

Two earlier attempts failed only in the new SQL test harness: first, the disposable fixture lacked an explicit active organization membership row required by the trusted assistant RPC; second, the service-role test attempted a direct SELECT that the fixture did not grant. The fixture was corrected and the unnecessary SELECT assertion removed. The final complete Python Quality workflow passed.

## 6. Remaining hardening

- The receipt content/title fingerprints still use MD5. Replace them with SHA-256 in a separate coordinated migration and test the stored fingerprint contract.
- The broader assistant API and service-role credential boundary still requires routine review; never expose the service-role key to clients, prompts, model output, or user-controlled configuration.
- The seven authoritative historical baseline SQL sources remain missing. Disposable PostgreSQL success does not prove canonical Supabase equivalence.

## 7. Outcome

- User/assistant message trust separation: **implemented**.
- Receipt relational integrity: **implemented in Phase 205**.
- Python tests and lint: **passed**.
- Full disposable PostgreSQL migration and SQL contract sequence: **passed**.
- Squid runtime and Durable Run contract checks: **passed**.
- Canonical DB query/migration and production deployment: **not performed**.

Current feature migration inventory: **46 timestamped SQL migrations**. Seven baseline SQL source files remain missing, so full reconstruction requires 53 source migration files. PR #7 remains open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`. AgentCore remains disconnected from Durable Run until baseline recovery and the approval-specific durable-resume gates are complete.
