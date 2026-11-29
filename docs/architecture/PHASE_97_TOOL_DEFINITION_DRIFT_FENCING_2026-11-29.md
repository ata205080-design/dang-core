# Phase 97 — Tool Definition Drift Fencing

Date: 2026-11-29

## Finding

Guardrails reloaded the current tenant-scoped tool definition before execution, but the stale-plan comparison checked only version, input schema, and workflow ID. Other security- and execution-relevant fields could drift while those three values remained unchanged: risk level, mandatory approval, enabled state, role allowlist, output schema, timeout, and registry identity.

The dispatcher has its own authorization and execution checks, but the Guardrail boundary should reject any changed tool definition before the plan is dispatched.

## Change

In `apps/api/src/dang/guardrails/engine.py`:

- Compare the complete current `ToolDefinition` against the exact definition embedded in the plan.
- Reject any difference, including same-version changes to risk, approval, role allowlist, schemas, timeout, or registry record identity.
- Preserve the existing live authorization and input-schema validation after the equality check.

In `tests/test_guardrails.py`:

- Added parameterized regression coverage for same-version drift in risk level, approval requirement, timeout, and output schema.
- Each case asserts the plan is rejected before any dispatcher invocation (GuardrailEngine is tested independently).

## Verification

- Both modified files were fetched back from the safe integration branch.
- The exact implementation and regression test are present.
- Tests have been authored but have not been successfully executed in a visible CI runner. No passing-test claim is made.

## Safety boundary

- Changes are confined to `integration/dang-backend-safe-consolidation-2026-11-29`.
- No Supabase/Neon schema or data changes.
- No n8n workflow changes or activation.
- No Cloudflare, billing, payment, secrets, production deployment, PR merge, or default-branch changes.
