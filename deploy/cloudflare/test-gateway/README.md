# DANG test gateway source snapshot

Captured from Cloudflare Workers script content API on 2026-11-28.

## Authoritative source export

- `bundle-2026-11-28.json` contains the complete multipart response for the test Worker source.
- `worker.js` is the current test entrypoint snapshot.
- `wrangler.toml` is test-only configuration.
- No secret values are included.

## Local Supabase-auth test configuration

Copy `.dev.vars.example` to `.dev.vars` and supply the test environment values out of band.

Required bindings:
- `DANG_SUPABASE_URL`: canonical Supabase project URL.
- `DANG_SUPABASE_PUBLISHABLE_KEY`: publishable key used with the user's bearer token for Auth and RLS-protected PostgREST calls.
- `DANG_GATEWAY_HMAC_KEY`: 32-byte hexadecimal HMAC key.
- `DANG_N8N_WEBHOOK_KEY`: existing test webhook shared secret.

The Worker does not need a Supabase service-role key. The agent execution route calls Supabase Auth `/auth/v1/user`, then queries `organization_members` using the same user token. RLS restricts the row to the authenticated user; the Worker additionally filters by requested organization and authenticated user ID, requires exactly one active membership, and derives role/department from that row.

## Migration status

This is a test-only partial migration. Conversation routes still use the legacy Neon test auth/database path. The HMAC proof is emitted but the n8n receiver has not yet been changed to verify it. No Cloudflare deployment was performed.
