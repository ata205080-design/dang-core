# Phase 12 — FastAPI Dispatcher ↔ n8n Tool Execution Gateway Contract Repair
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## 1. Confirmed mismatch
The FastAPI Agent Core factory targets the n8n `/webhook/dang-tool-execute` contract. The live draft workflow `WdeE1qxaue8yoHeR` (DANG — Tool Execution Gateway) validates:
- `actor.verified === true`;
- `actor.tenant_id === organization_id`;
- `registry_resolution.verified === true` and source `trusted_core_registry`;
- exact organization/tool/version/workflow binding;
- enabled and approved registry flags;
- a UUID `registry_record_id`.

Before this phase, FastAPI sent only actor user ID and role, and no registry_resolution object. Therefore the checked-in adapter and the matching n8n gateway were not contract-compatible. This is separate from the Cloudflare public-ingress proof path.

## 2. Minimal code repair applied on integration branch
Three runtime source files and two existing test files were updated:
1. `ToolDefinition` now carries optional `registry_record_id` for compatibility with in-memory/test definitions.
2. `SupabaseToolRegistry` now selects the existing `tool_registry.id` and maps it into `ToolDefinition.registry_record_id`. No schema change or new column is needed.
3. `ToolDispatcher` now forwards:
   - the authenticated Core actor context with `verified: true` and tenant ID;
   - a `registry_resolution` object containing the tenant/tool/version/workflow binding, enabled/approved flags, trusted source marker and the DB registry row ID.
4. `tests/test_supabase_registry.py` now supplies the existing registry row UUID and checks that it is surfaced.
5. `tests/test_tool_dispatcher.py` checks the forwarded actor and registry binding.

This preserves the existing Supabase registry as the source of truth. No client-supplied identity or registry fields were added. The verification markers are server-constructed and are trustworthy only within the service-to-service boundary authenticated by the n8n header credential; they are not cryptographic proof by themselves.

## 3. Security boundary and unresolved items
- The n8n webhook uses an HTTP Header Auth credential with ID `C5EYoCkLZMfhqbqD`, named `Header Auth account`, in the DANG team project. Credential secret values were not read or exposed.
- The credential metadata does not disclose its configured header name or purpose. Therefore exact alignment with FastAPI's `X-DANG-Gateway-Key` remains unverified until the credential's non-secret configuration is inspected in n8n.
- The tool gateway draft is inactive and unpublished. No execution was triggered.
- The DB registry tables currently contain zero tool and workflow rows. This means the runtime registry path is not yet configured for any tenant, and no positive business-tool dispatch can be proven.
- The current gateway validates the registry binding fields supplied by trusted Core; it does not independently query Supabase to revalidate registry state at execution time. The Core performs tenant-scoped registry lookup immediately before dispatch. If stronger TOCTOU protection is required, add a narrowly scoped registry revalidation RPC or short-lived signed registry assertion in a separate design, without exposing service credentials to n8n.
- The API-to-n8n shared-key contract remains distinct from Cloudflare's public-user JWT/HMAC contract. Do not mix the two.

## 4. Verification status
Source changes were committed individually to the integration branch. The changed files were read back from GitHub after update. The Python test suite was not executed in this environment; GitHub Actions runner availability/quota remains a separate constraint. The n8n live workflow was inspected but not executed, activated or published.

## 5. Gate
| Requirement | Status |
|---|---|
| Supabase tool registry record ID | Source mapping added |
| Dispatcher actor/tenant envelope | Source mapping added |
| Dispatcher registry resolution envelope | Source mapping added |
| Existing tests updated | Source changes committed; execution pending |
| Header credential ID reused | Confirmed |
| Header name matches adapter | Not verified (credential metadata redacted) |
| Tenant registry rows configured | No rows currently present |
| n8n gateway positive E2E | Not run |
| Workflow activation/publication | Not performed |

## Outcome
The structural payload mismatch has been repaired in code on the safe integration branch without schema migration, workflow mutation, activation or production deployment. The next ordered gate is test execution, confirmation of the non-secret header credential configuration, and a disposable-tenant read-only/side-effect-free positive contract test. Do not activate the business tool gateway until those gates pass.
