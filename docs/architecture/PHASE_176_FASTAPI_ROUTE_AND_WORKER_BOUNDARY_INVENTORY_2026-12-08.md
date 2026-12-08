# Phase 176 — FastAPI Route and Worker Boundary Inventory

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Result

The current branch already has dedicated Agent and Operations routers. They are not inline route closures in `dang.app`; both are included by the application and resolve the same `RuntimeDependencies` instance. No route extraction or API relocation was necessary in this phase.

## Public route inventory

| Route | Methods | Owning module | Caller boundary |
|---|---|---|---|
| `/health` | GET | `dang.api.v1.health` | Public liveness response only |
| `/v1/agent/run` | POST | `dang.api.v1.agent` | Supabase bearer token; authenticated organization membership and trusted actor context |
| `/v1/operations/accept` | POST | `dang.api.v1.operations` | Supabase bearer token; verified identity and tenant scope |
| `/v1/operations/{operation_id}` | GET | `dang.api.v1.operations` | Supabase bearer token; tenant-scoped ledger read |
| `/v1/operations/{operation_id}/resolve` | POST | `dang.api.v1.operations` | Supabase bearer token; owner/admin/manager resolution gate |
| `/v1/approvals` | GET | `dang.tools.approval_api` | Supabase bearer token forwarded to user-scoped persistence/RPC |
| `/v1/approvals/{approval_id}/decision` | POST | `dang.tools.approval_api` | Supabase bearer token; SQL derives approver from auth.uid and checks role/self-approval |
| `/v1/billing/plans` | GET | `dang.billing.api` | Supabase bearer token |
| `/v1/billing/usage` | POST | `dang.billing.api` | Supabase bearer token; tenant and usage/idempotency checks |
| `/v1/billing/subscriptions/{organization_id}` | GET | `dang.billing.api` | Supabase bearer token; organization membership |
| `/v1/billing/google-play/account-binding/{organization_id}` | GET | `dang.billing.api` | Supabase bearer token; organization membership |
| `/v1/billing/google-play/purchases` | POST | `dang.billing.api` | Supabase bearer token; owner/admin purchase activation gate |
| `/v1/billing/ledger/{organization_id}` | GET | `dang.billing.api` | Supabase bearer token; organization membership |
| `/v1/billing/google-play/notifications` | POST | `dang.billing.google_play_rtdn_api` | Google Play Pub/Sub OIDC verification; separate from user bearer routes |
| `/v1/knowledge/documents` | POST | `dang.knowledge.api` | Supabase bearer token; organization-scoped storage/repository operations |
| `/v1/knowledge/documents/{document_id}/ingest` | POST | `dang.knowledge.api` | Supabase bearer token; document/organization checks |
| `/v1/knowledge/documents/{document_id}/status` | GET | `dang.knowledge.api` | Supabase bearer token; organization-scoped status |
| `/v1/knowledge/documents/{document_id}/queue` | POST | `dang.knowledge.api` | Supabase bearer token; organization-scoped queue operation |
| `/v1/knowledge/search` | POST | `dang.knowledge.api` | Supabase bearer token; active organization membership and tenant-scoped retrieval |
| `/v1/privacy/account-deletion` | POST, GET | `dang.privacy.api` | Supabase bearer token; subject is derived from authenticated user |
| `/internal/recovery/run-batch` | POST | `dang.app.create_app` | Hidden from OpenAPI; configured recovery key compared with constant-time comparison |
| `/internal/operations/run-batch` | POST | `dang.api.v1.operations` | Hidden from OpenAPI; configured operation worker key compared with constant-time comparison |

## Shared runtime and route ownership

- `create_app` constructs one `RuntimeDependencies` object and stores it at `app.state.runtime`.
- Agent, Operations, Billing, Knowledge, Privacy, and Approval handlers resolve that same runtime object through `get_runtime(request)` or a helper built on it.
- Compatibility `app.state` aliases remain mapped to the same runtime instances.
- Google Play RTDN uses its separate service-account/OIDC verification boundary; it is not treated as a user bearer endpoint.
- Internal worker endpoints remain registered for configured server-to-server use but excluded from the public OpenAPI document.

## Regression protection added

`tests/test_api_v1_router.py` now checks:
- public route/method contracts remain registered;
- internal recovery and operations worker endpoints remain registered;
- internal endpoints remain absent from OpenAPI;
- the shared application runtime remains the same instance across routers.

## Scope and limitations

This is a source-level route inventory and regression contract. It does not replace the identity/RLS audit in Phase 173 or prove production reverse-proxy/network isolation. The health endpoint intentionally exposes only liveness and no tenant or secret data.

## Safety

No route paths, request/response schemas, auth behavior, RLS, RPCs, migrations, secrets, worker settings, or deployment configuration were changed. No live database mutation, deployment, worker activation, or merge was performed.
