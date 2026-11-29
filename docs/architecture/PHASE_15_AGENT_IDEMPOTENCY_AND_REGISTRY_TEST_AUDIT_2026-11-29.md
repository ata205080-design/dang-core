# Phase 15 — Agent Core Idempotency Producer and Registry Mapping Verification
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope
Reviewed the producer of ToolExecutionRequest idempotency keys and strengthened the Supabase registry unit test. No production service, database, n8n workflow, or credentials were changed.

## 1. Idempotency key producer
The existing Agent Core creates a SHA-256 hex digest from a canonical JSON object containing organization ID, request ID, step ID, tool ID/version and resolved arguments. SHA-256 hex output is exactly 64 lowercase hexadecimal characters, which satisfies the n8n gateway's required 16–128 character `[A-Za-z0-9:_-]` contract. The Phase 13 input validation therefore matches both the gateway and the current Agent Core producer.

The existing database constraint permits up to 200 characters, so the stricter application contract remains compatible with existing persistence and requires no schema migration.

## 2. Registry ID mapping test strengthened
The Phase 12 Supabase registry test previously asserted only that a registry UUID was present. It now:
- creates a deterministic expected `registry_record_id`;
- returns that exact UUID from the mocked `tool_registry` row;
- asserts that SupabaseToolRegistry returns the identical UUID;
- asserts the REST select projection explicitly includes the `id` column.

This tests the actual data mapping rather than merely checking non-null output. The updated test source was read back from GitHub and verified.

## 3. Remaining verification constraints
- Python test/lint execution is still unavailable: GitHub Actions jobs terminate before exposing any step or log. No test result is claimed.
- The n8n Header Auth credential metadata still does not expose the configured header name. Secret values were not accessed.
- The canonical production registry tables remain empty. No tool or workflow records were seeded.
- The n8n Tool Execution Gateway remains inactive and unpublished.

## Gate
| Requirement | Status |
|---|---|
| Agent Core SHA-256 idempotency producer | Source-verified; matches gateway format |
| Database key-length compatibility | Source/schema compatible |
| Exact registry UUID mapping | Test strengthened and source-verified |
| Test/lint execution | Pending CI runner availability |
| Header Auth name alignment | Unverified |
| Positive disposable E2E | Blocked by test environment and empty registry |
| Production activation or data mutation | None |

## Outcome
The request producer and execution gateway now agree on the idempotency format, and the registry UUID mapping has a precise regression assertion. The next valid action is to restore observable test execution and create an isolated disposable test fixture. Do not advance to MCP, external connectors, Multi-Agent, or API Management until the execution and approval gates have passed.
