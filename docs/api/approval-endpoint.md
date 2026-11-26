# DANG Core API

## Local run

Install the project and development dependencies:

```bash
python -m pip install -e ".[dev]"
```

Configure the server-side Supabase credentials as environment variables:

```bash
export SUPABASE_URL="https://YOUR_PROJECT.supabase.co"
export SUPABASE_SECRET_KEY="YOUR_SERVER_SIDE_SECRET_KEY"
```

Start the API with an ASGI factory:

```bash
uvicorn dang.app:create_app --factory --app-dir apps/api/src --host 127.0.0.1 --port 8000
```

The approval decision endpoint is:

```http
POST /v1/approvals/{approval_id}/decision
Authorization: Bearer <user_supabase_access_token>
Content-Type: application/json

{
  "decision": "approved",
  "reason": "Reviewed by an authorized manager"
}
```

The user's Supabase access token is forwarded as the PostgREST bearer token.
The database function derives the actor from `auth.uid()`, checks active
organization role membership, prevents self-approval, locks the approval row,
and only allows a pending, unexpired request to transition.

The server-side secret key is never returned to the client. The API must be
served only over HTTPS outside local development.

## Health

`GET /health` returns a process-level health response. It does not claim that
Supabase or n8n is reachable.
