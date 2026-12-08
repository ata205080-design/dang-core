# Phase 170 — Shared FastAPI Runtime Composition

Date: 2026-12-08

## Goal

Align the existing API modules with the canonical `map.plan` direction: one FastAPI application owns one composed runtime graph, and domain routers resolve their shared services from that graph. Domain packages remain organized by responsibility, but they are not separate applications or independently constructed service stacks.

## Implemented

- Added `dang.core.dependencies.RuntimeDependencies` as the application-scoped service graph.
- Added `get_runtime` and focused accessors for Agent Core, Identity, Billing, and Knowledge.
- Updated `create_app` to construct the graph once and publish it as `app.state.runtime`.
- Preserved the established `app.state` attributes as compatibility aliases to the same service instances.
- Updated Billing, Knowledge, Privacy, and Approvals routers to resolve shared runtime services through `get_runtime(request)`.
- Added a test asserting that FastAPI request dependencies resolve the exact service instances owned by the application runtime.

## Compatibility and safety

- Existing endpoint paths, request/response schemas, authentication checks, and domain service implementations were not intentionally changed.
- The current Agent and Operations route handlers remain registered by `create_app`; extracting them into router factories is a subsequent step and must preserve their closure-injected dependencies and behavior.
- No production database migration, deployment, secret update, worker activation, scheduler activation, or PR merge was performed.

## Verification status

- Static source review confirms the four domain routers use the shared runtime access path for their core services.
- The new dependency wiring test is committed.
- GitHub Actions must complete against the final commit before this phase is marked verified. An earlier in-progress workflow run does not verify later commits.
