# Phase 172 — Agent and Operations Router Extraction

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Goal

Move the existing Agent and Operations HTTP handlers out of `dang.app` without changing their public paths, request/response contracts, identity checks, tenant boundaries, role checks, worker credential checks, or runtime service instances.

## Changes

- Added `apps/api/src/dang/api/v1/contracts.py` for the existing Agent and Operations request models. `dang.app` continues to re-export the model names for compatibility.
- Added `apps/api/src/dang/api/v1/agent.py` for `POST /v1/agent/run`.
- Added `apps/api/src/dang/api/v1/operations.py` for:
  - `POST /v1/operations/accept`
  - `GET /v1/operations/{operation_id}`
  - `POST /v1/operations/{operation_id}/resolve`
  - hidden internal `POST /internal/operations/run-batch`
- Both routers resolve the same application-owned `RuntimeDependencies` through the request's FastAPI application. They do not construct their own Agent Core, identity provider, conversation store, operation ledger, or worker.
- Added the operation worker webhook credential to the runtime graph so the hidden worker endpoint retains its existing constant-time credential comparison. The credential is not passed to the lifespan factory.
- `dang.app.create_app` remains responsible for composing the runtime and including the routers. The existing internal recovery endpoint remains in place pending its own isolated extraction and regression coverage.

## Preserved behavior

- Agent requests still require a bearer token and authenticated active organization membership.
- The authenticated identity, not caller-supplied role/permissions, builds `TrustedExecutionContext`.
- Conversation creation, tenant-scoped loading, idempotency conflict handling, user/assistant message persistence, summary refresh, and safe harness response shaping remain in the Agent handler.
- Operation acceptance still requires authenticated membership and calls the existing Agent Core acceptance path.
- Operation status still authenticates the supplied token and uses the existing tenant-scoped ledger lookup.
- Unknown-outcome resolution still restricts the action to owner/admin/manager and records the authenticated resolver identity.
- The internal operation worker endpoint remains hidden from OpenAPI and retains the existing minimum credential-length check, constant-time key comparison, batch limit validation, and worker execution behavior.
- Existing paths and methods are locked by `tests/test_api_route_inventory.py`; existing Agent and Operations endpoint tests continue to exercise their authorization and response behavior.
- New tests verify the hidden operation worker endpoint is excluded from OpenAPI, rejects an incorrect key, accepts the configured key, and fails closed when no key is configured.

## Verification evidence

Latest verified code commit: `cec7e23db13c791cf4b424e4282c42ded22c8c1a`

- Python test suite: **881 passed**, 2 existing deprecation warnings.
- Ruff: **All checks passed**.
- Baseline replay: success.
- Squid egress proxy runtime: success.
- CI run: [Python Quality](https://github.com/ata205080-design/dang-core/actions/runs/48034748942)
- CI run: [Squid Egress Proxy Runtime](https://github.com/ata205080-design/dang-core/actions/runs/48034749058)

## Scope and safety

- No live Supabase migration or mutation was performed.
- No secrets were changed.
- No worker or scheduler was activated.
- No deployment or merge was performed.
- PR #33 remains Draft.

## Next steps

1. Extract the remaining internal recovery endpoint only with its webhook key carried through the same runtime and dedicated authentication regression tests.
2. Build a complete route inventory including hidden internal routes, methods, authentication mechanism, tenant scope, and handler owner.
3. Audit the shared identity and tenant boundary across Agent, Operations, Knowledge, Billing, Privacy, and Approval routers.
4. Review Guardrails and Agent Core end-to-end before changing any policy or model behavior.
