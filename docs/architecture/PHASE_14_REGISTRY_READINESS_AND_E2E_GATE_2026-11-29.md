# Phase 14 — Registry Readiness, CI Observability and Safe E2E Gate
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope
Read-only inspection of the canonical DANG Supabase tool/workflow registry schema and RLS, n8n Header Auth credential metadata, and recent GitHub Actions outcomes. No database rows, migrations, secrets, n8n credentials, workflows, or deployments were changed.

## 1. Canonical Supabase registry state
Live project: `xxcofgrqofonjqrckkze`.

The live `public.tool_registry` and `public.workflow_registry` tables both exist and currently contain zero rows. Their schemas include the fields consumed by `SupabaseToolRegistry`:
- tool registry: `id`, `organization_id`, `tool_key`, `description`, `is_enabled`, `risk_level`, `required_roles`, `config`;
- workflow registry: `id`, `organization_id`, `workflow_key`, `n8n_workflow_id`, `is_enabled`, `risk_level`, `required_roles`, `config`.

The registry has tenant-scoped uniqueness constraints on `(organization_id, tool_key)` and `(organization_id, workflow_key)`, FK to organizations, and risk/key checks. Both tables have RLS policies: members can select their own organization's rows; owner/admin can insert, update and delete. This matches the backend's organization-scoped lookup and management boundary.

No registry records were inserted. Without an existing authorized organization and reviewed tool/workflow configuration, creating production rows would be unsafe and would enable new business operations. The empty registry means no live positive tool dispatch can currently be demonstrated.

## 2. Idempotency storage compatibility
The existing execution persistence migration accepts DB idempotency keys of 16–200 characters. The n8n gateway's stricter contract accepts 16–128 characters with `[A-Za-z0-9:_-]`. Phase 13 aligned the application request model to the stricter n8n subset. This remains compatible with the existing DB constraint; no migration is needed.

## 3. n8n credential evidence
The DANG Tool Execution Gateway references the existing Header Auth credential ID `C5EYoCkLZMfhqbqD` in the DANG team project. The credential listing returns only metadata and intentionally omits secret/configuration fields. It does not disclose the configured header name. Therefore, whether it matches FastAPI's `X-DANG-Gateway-Key` remains unverified. No credential secret was read, changed or exposed.

## 4. CI observability
The latest GitHub Actions Python Quality run for the branch ends in failure within approximately three seconds. The job has no step records and no downloadable logs. The companion SQL workflow behaves similarly. This does not prove a Python test/lint failure; the runner never exposes an executed step. Repeated automatic push runs have the same symptom. No further reruns were triggered because runner availability and Actions quota are unknown.

## 5. Safe verification blockers
A positive E2E is blocked on three independent facts:
1. Python tests/lint have not produced observable execution results.
2. Header Auth's non-secret header-name configuration cannot be read from the available credential metadata.
3. Both live registry tables are empty, so there is no authorized tool/workflow record to dispatch.

A positive test should use a disposable organization and a harmless read-only child workflow, with no production business side effects. It must not be simulated by setting `actor.verified` or registry flags from a client, nor by inserting unreviewed production registry rows.

## 6. Gate
| Requirement | Status |
|---|---|
| Supabase registry tables/schema | Present and source-compatible |
| Tenant uniqueness and role RLS | Present |
| Registry records | 0 tools / 0 workflows |
| App/n8n idempotency key contract | Aligned in source |
| Header Auth credential reference | Present |
| Header name matches FastAPI | Unverified |
| GitHub Actions test steps/logs | Not available |
| Positive disposable E2E | Blocked |
| Production DB/workflow/credential mutation | None |

## Outcome and ordered next step
The execution payload contract is now structurally aligned, but end-to-end execution remains blocked by environment readiness, not by a proven failing test. Next, resolve GitHub Actions runner/organization billing availability outside application code; then confirm the Header Auth field name without exposing its value; then provision a disposable tenant and a read-only tool/workflow pair in an isolated test project. Only after these checks should a positive contract E2E run. Keep production registry tables empty until the owner explicitly approves specific tools and workflows.
