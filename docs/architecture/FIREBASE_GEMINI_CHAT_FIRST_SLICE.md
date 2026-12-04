# Firebase-authenticated Gemini chat: first slice

## Order approved
This slice is intentionally first: Firebase ID-token verification, server-side organization resolution, quota check, Gemini streaming call, and SSE response. The database/auth reset and five-domain isolation suite follow in separate reviewed increments.

## Runtime configuration
- `DANG_FIREBASE_PROJECT_ID`: Firebase project ID used as the ID-token audience.
- `DANG_CHAT_MEMBERSHIPS_JSON`: temporary server-side membership allow-list, e.g.
  `{"firebase-uid":{"organization_id":"org-id","role":"owner"}}`.
- `DANG_LLM_GEMINI_API_KEY` (or `GEMINI_API_KEY`): server-side Gemini API key.
- `DANG_CHAT_GEMINI_MODEL`: Gemini model ID (defaults to `gemini-3.1-flash-lite`).

The client sends `message`, optional `language`, and `organization_id` as an organization selector. The selector is not proof of membership and cannot set a role. The server verifies the Firebase ID token, resolves the caller's active membership and role for that selected organization, and rejects requests without an active membership. The temporary membership stub is explicitly development/test-only; production must use the database-backed resolver.

## Endpoint
`POST /v1/chat` with `Authorization: Bearer <Firebase ID token>` and a JSON body containing `message`, `organization_id`, and optional `language` returns Server-Sent Events:
- `event: delta` for generated text chunks
- `event: done` after completion
- `event: error` for a provider failure after the stream starts

## Limits and safety
The first-slice quota is process-local and development-only. It is not durable, distributed, or a billing ledger. Replace it with the central quota service before production. Firebase verification uses Google's Firebase ID-token verifier. Gemini credentials remain server-side. No live database is read or written by this endpoint.

## Follow-on work (not claimed complete)
1. Authoritative clean-install baseline with TEXT Firebase UID keys and all dependent foreign keys.
2. One shared Firebase auth dependency and central permission engine for every API route.
3. Guarded reset migration: row-count preflight, explicit confirmation flag, transaction and separate tested rollback.
4. Tenant isolation tests for knowledge, conversations, approvals, billing and durable runs.
5. Full clean-install replay and security tests on throwaway PostgreSQL.
