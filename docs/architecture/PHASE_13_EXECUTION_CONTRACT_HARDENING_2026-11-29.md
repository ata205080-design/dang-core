# Phase 13 — Execution Contract Hardening
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope
Follow-up to Phase 12. Reviewed the exact n8n Tool Execution Gateway validator against FastAPI ToolExecutionRequest, SupabaseToolRegistry and ToolDispatcher. No production service, database, n8n workflow or credential was changed.

## Finding
The n8n gateway accepts `execution.idempotency_key` only when it matches `^[A-Za-z0-9:_-]{16,128}$`. FastAPI previously accepted any string of 16–200 characters. Thus a key could pass FastAPI validation and durable reservation, then be rejected by n8n due to unsupported characters or excessive length. This is a deterministic contract mismatch.

## Repair applied
- Tightened `ToolExecutionRequest.idempotency_key` to 16–128 characters using the exact n8n allowed character set.
- Added contract tests for one accepted key and rejection of short, whitespace, slash-containing and overlong keys.
- Existing actor and registry assertions from Phase 12 remain in place.
- The production Supabase registry always supplies the existing tool row UUID, which is now carried into `registry_resolution.registry_record_id`; no migration or schema change was required.

## Important boundaries
- `registry_record_id` remains optional on the general ToolDefinition model to avoid breaking non-Supabase/in-memory test and extension adapters. The production Supabase registry maps it from the real `tool_registry.id`; n8n rejects a missing/non-UUID value. A production positive dispatch therefore cannot silently proceed without the canonical registry record.
- `actor.verified` is constructed inside the authenticated FastAPI service after Supabase token and active membership checks; it is not copied from model or mobile input.
- `registry_resolution` is likewise constructed by the Core after tenant-scoped tool/workflow lookup, role intersection, risk consistency and schema validation.
- n8n's shared-key webhook is a private service-to-service boundary, not a replacement for end-user JWT verification. The Cloudflare public ingress path remains separate.

## Verification
- Updated files were read back from GitHub after commits.
- GitHub Actions currently creates jobs that terminate within seconds with no step list/logs. This does not establish a Python test or lint failure; it indicates the jobs did not reach an observable step. No expensive rerun was triggered because runner/quota availability has not been established.
- No local test runner is connected in this session; test execution remains pending.
- n8n gateway remains inactive and unpublished. No workflow was executed or activated.

## Gate
| Check | Result |
|---|---|
| FastAPI/n8n idempotency length | Aligned in source |
| FastAPI/n8n idempotency charset | Aligned in source |
| Actor and tenant fields | Aligned in source |
| Registry record ID | Mapped from existing Supabase row |
| Existing DB schema | Unchanged |
| Test source coverage | Added/updated |
| Python tests and lint executed | Pending |
| n8n credential header name | Still unverified |
| Positive n8n dispatch E2E | Pending |
| Production workflow activation | Not performed |

## Next ordered step
Resolve the CI runner availability and execute the existing Python quality suite. Then verify only the non-secret HTTP Header Auth configuration and run a side-effect-free positive contract test in a disposable environment. Do not populate production tool registry rows or activate workflows as part of this verification.
