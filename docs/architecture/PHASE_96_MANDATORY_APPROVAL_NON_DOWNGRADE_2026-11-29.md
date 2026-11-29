# Phase 96 — Mandatory Approval Non-Downgrade

Date: 2026-11-29

## Finding

The Agent Core checked that each Guardrail step referred to the same plan step and tool, and checked that the aggregate Guardrail status matched the Guardrail step flags. It did not independently verify that a Guardrail decision preserved a tool's mandatory approval requirement.

A tool marked `approval_required`, or a tool classified `high` / `critical`, must not be downgraded to an unapproved step by a malformed or regressed Guardrail implementation.

The Tool Dispatcher independently enforces approval for high/critical and explicitly approval-required tools. That remains an important second boundary; this phase adds an earlier fail-closed check in Agent Core so execution does not proceed under a contradictory Guardrail decision.

## Change

In `apps/api/src/dang/core/agent.py`:

- Derive mandatory approval from the trusted planned tool definition.
- Treat `approval_required=true`, `RiskLevel.HIGH`, and `RiskLevel.CRITICAL` as mandatory approval.
- Reject a Guardrail step that sets `approval_required=false` for such a tool.
- Preserve the existing ability for Guardrails to require additional approvals for otherwise lower-risk tools.

In `tests/test_agent_core.py`:

- Added a regression test for a high-risk tool whose Guardrail decision incorrectly says approval is not required.
- Assert that Agent Core raises `GuardrailDenied` and the dispatcher is never invoked.

## Verification

- Both changed files were fetched back from the safe integration branch after writing.
- The expected code and regression test are present in the fetched contents.
- Tests have been authored but have not yet been executed successfully in a visible CI runner. No passing test claim is made.

## Safety boundary

- Changes are confined to `integration/dang-backend-safe-consolidation-2026-11-29`.
- No Supabase or Neon database/schema/data changes.
- No n8n workflow changes or activation.
- No Cloudflare, billing, payment, secrets, or production deployment changes.
- No pull request merge or default-branch changes.
