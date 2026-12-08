# Phase 174 — Agent Core and Guardrail Execution Review

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Scope

Review the current planner → guardrail → dispatcher → approval → response path. No changes were made to tool policy, model selection, or execution behavior in this phase.

## Verified protections

1. **Untrusted input boundary:** the planner system instruction treats user content, retrieved knowledge, and conversation history as untrusted evidence rather than instructions. It explicitly forbids inventing tools, permissions, tenant IDs, users, approvals, or execution results.
2. **Tool catalog boundary:** the planner only receives enabled tools permitted for the verified actor role. It rejects duplicate tool IDs, invented tool IDs, invalid arguments, invalid dependencies, and invalid bindings.
3. **Mandatory policy pass:** Agent Core calls `GuardrailEngine.evaluate_plan` after planning and before dispatch. The guardrail reloads the tool definition from the active organization registry and checks enabled state, tenant ownership/global scope, current role/permission, version, input schema, execution target, dependency ordering, and JSON Schema validity.
4. **Risk gate:** the current registry definition determines whether a tool requires human approval; high/critical risk and explicitly approval-required tools are gated.
5. **Per-dispatch revalidation:** the dispatcher reloads the current tool, runs `authorize_tool`, validates the current input schema, checks approval state and snapshot binding, and uses the configured provider adapter. The guardrail result is not treated as a permanent authorization token.
6. **Approval integrity:** approval validation binds organization, request, requester, tool/version, and payload fingerprint. The SQL decision function derives the approver from `auth.uid()`, enforces manager roles, prevents self-approval, and requires pending/unexpired state.
7. **Durable execution:** the durable harness journals tool intent and uses leases/checkpoints; recovery remains fail-closed for unverifiable external outcomes and does not blindly replay uncertain side effects.

## Security-classifier integration gap

The inspected `dang-core` repository contains a deterministic `GuardrailEngine`, planner constraints, tool policy, approval checks, and model routing for the tasks `planning`, `response`, and `summarization`.

It does **not** contain:
- an Android/Kotlin client tree,
- a `GuardrailManager` implementation,
- a dedicated `security` model task in the server model router,
- or an adapter that invokes the previously described dedicated Gemini security-classifier model before RAG/planning.

This is a repository-boundary finding, not proof that the Android app lacks the classifier. The Android source is not part of this repository snapshot. The existing deterministic guardrails must remain intact; they are not a substitute for the separate prompt-injection classifier, and the classifier must not replace authorization, RLS, or tool policy.

No speculative classifier, empty interface, or fake model integration was added. Correct integration requires the actual Android classifier contract and an agreed trust boundary: what is classified, where the decision is enforced, how timeouts/failures behave, and whether the same check is repeated server-side for requests that can bypass the Android client.

## Evidence reviewed

- `apps/api/src/dang/planner/planner.py`
- `apps/api/src/dang/guardrails/engine.py`
- `apps/api/src/dang/core/agent.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/policy.py`
- `apps/api/src/dang/core/runtime_factory.py`
- `docs/architecture/guardrails.md`
- `tests/test_planner.py`
- `tests/test_guardrails.py`
- `tests/test_agent_core.py`
- `tests/test_dispatcher_risk_approval.py`
- `tests/test_run_recovery.py`

## Conclusion and next action

The existing server-side plan authorization, role enforcement, approval, and dispatch chain is structurally connected and has dedicated regression coverage. The outstanding integration item is to reconcile the Android security-classifier contract with this backend without weakening the existing server-side controls.

Next: inspect the actual Android `GuardrailManager` and its Gemini classifier contract from the correct client repository, then design a server-enforced security task only if the trust-boundary analysis requires it. Do not alter existing Gemini model defaults or activate any provider configuration without evidence and approval.

## Safety

No live database changes, secret changes, worker activation, deployment, or merge was performed.
