# DANG Core API

## Local run

Install the project and development dependencies:

```bash
python -m pip install -e ".[dev]"
```

Configure server-side Supabase credentials:

```bash
export SUPABASE_URL="https://YOUR_PROJECT.supabase.co"
export SUPABASE_SECRET_KEY="YOUR_SERVER_SIDE_SECRET_KEY"
```

Start the API:

```bash
uvicorn dang.app:create_app --factory --app-dir apps/api/src --host 127.0.0.1 --port 8000
```

## Pending approvals inbox

```http
GET /v1/approvals?limit=25&offset=0
Authorization: Bearer <user_supabase_access_token>
```

The inbox is scoped in PostgreSQL to organizations where the authenticated
user currently has an active owner, admin, or manager role. It returns only
pending, unexpired requests created by another user. The caller cannot submit
organization IDs or roles to widen the query.

Response shape:

```json
{
  "items": [],
  "total": 0,
  "limit": 25,
  "offset": 0
}
```

The maximum page size is 100.

## Decide an approval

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

## Security and deployment notes

The server-side secret key is never returned to the client. Serve the API only
over HTTPS outside local development. Apply the checked-in migrations only
after review and explicit deployment approval.

`GET /health` returns process-level health only; it does not claim that
Supabase and the configured Python tool runtime are reachable.
