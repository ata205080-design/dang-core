# Phase 174 — Agent Core and Guardrail Execution Review

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Pull request: #33 (Draft; not merged)

## Existing server-side protections

1. The planner treats user content, retrieved knowledge, and conversation history as untrusted evidence rather than instructions. It forbids invented tools, permissions, tenant IDs, users, approvals, and execution results.
2. The planner only receives enabled tools permitted for the verified actor role. It rejects duplicate or invented tool IDs, invalid arguments, invalid dependencies, and invalid bindings.
3. `GuardrailEngine.evaluate_plan` reloads the active organization tool definition and checks enabled state, tenant ownership/global scope, current role/permission, version, input schema, execution target, dependency ordering, and JSON Schema validity.
4. Current registry risk and approval settings determine whether human approval is required.
5. The dispatcher reloads the current tool, reruns `authorize_tool`, validates the current input schema, checks approval state and snapshot binding, and uses the configured provider adapter.
6. Approval SQL derives the approver from `auth.uid()`, enforces manager roles, prevents self-approval, and requires pending/unexpired state.
7. Durable execution journals tool intent and uses leases/checkpoints; recovery remains fail-closed for unverifiable external outcomes.

## Android client classifier verified from the uploaded source archive

The Library artifact `DANG_crystal_hero_ui_update.zip` (and its immediately preceding `dang (4).zip`) was inspected separately from the backend repository. The Android source confirms the previously described classifier is already built and wired:

- `AppContainer` injects `AiSafetyEvaluator` into the existing `GuardrailManager`.
- `AiSafetyEvaluator` delegates to `DangAiRepository.evaluateSecurityFilter`.
- The repository invokes `GeminiModelManager` with `AiTaskType.SECURITY_EVALUATION`.
- The default security model is `gemini-3.5-flash-lite`; its model catalog marks it security-analysis-only.
- `SECURITY_EVALUATION` is marked `failClosedSecurity=true`, has no fallback, and is excluded from general manual model selection.
- Chat and Knowledge ViewModels call `evaluateWithAiDomain` before their RAG/chat processing paths.
- Existing Android tests cover local normalization, Persian/Arabic and bidi obfuscation, classifier errors, missing evaluator, ambiguous verdicts, and explicit SAFE/BLOCKED responses.

### Android hardening findings

Two narrowly scoped inconsistencies were found in the uploaded client source:

1. `GuardrailManager.evaluateWithAi` accepts a response containing the word `SAFE` if it does not also contain `BLOCKED`; it should accept only the exact normalized verdict `SAFE`. A sentence such as `SAFE, but...` currently passes.
2. `GeminiCapabilityResolver` permits `MODEL_LLM_FLASH` as a `SECURITY_EVALUATION` override, and `MultiGeminiManagerTest` explicitly tests that override. The normal UI does not offer this override, but the manager/configuration API permits it. This conflicts with the dedicated-only security model rule. The default policy itself is already correct and fail-closed.

The uploaded Android archive has not been modified in this phase.

## Backend trust-boundary gap and implementation

The `dang-core` repository did not previously enforce the AI security classifier on requests that call FastAPI directly. A client-only check can be bypassed by a caller that invokes the backend API without using the Android UI.

The current branch adds a server-side counterpart while preserving the existing deterministic tool guardrails:

- `dang.guardrails.prompt_security.GeminiPromptSecurityGuard` performs Unicode normalization and the English/Persian local blocklist, then requires the dedicated model to return exactly `SAFE`.
- The provider is isolated as `gemini_security`, supports only the `security` task, and is fixed to `gemini-3.5-flash-lite`.
- Its routing policy allows only that provider and disables fallback. It cannot silently fall back to the general LLM or Ollama.
- Production Agent Core runtime requires the classifier. Missing credentials/configuration, provider errors, restricted-data cloud-policy conflicts, and ambiguous verdicts fail closed.
- Agent Core invokes the classifier before Knowledge search, RAG, planning, or tool dispatch.
- Security model usage is included in harness usage accounting.
- Blocked requests map to HTTP 403; unavailable security verification maps to HTTP 503.
- Existing `GuardrailEngine`, tool authorization, RBAC, approval checks, RLS, and durable execution remain separate and mandatory.

Configuration:
- `DANG_LLM_GEMINI_SECURITY_MODEL` is fixed to `gemini-3.5-flash-lite`.
- `DANG_LLM_GEMINI_SECURITY_API_KEY` may be supplied separately; otherwise the existing `DANG_LLM_GEMINI_API_KEY` is reused.
- The security classifier requires cloud access. If the global model policy is local-only, Agent Core refuses to start rather than silently weakening the security boundary.
- Restricted-classification requests are not sent to a cloud model; the classifier fails closed when no eligible local provider exists.

## Evidence reviewed

- Backend: `apps/api/src/dang/planner/planner.py`, `apps/api/src/dang/guardrails/engine.py`, `apps/api/src/dang/guardrails/prompt_security.py`, `apps/api/src/dang/core/agent.py`, `apps/api/src/dang/core/runtime_factory.py`, `apps/api/src/dang/providers/gemini.py`, `apps/api/src/dang/tools/dispatcher.py`, `apps/api/src/dang/tools/policy.py`.
- Tests: `tests/test_planner.py`, `tests/test_guardrails.py`, `tests/test_agent_core.py`, `tests/test_agent_runtime_factory.py`, `tests/test_prompt_security.py`, `tests/test_agent_api.py`, `tests/test_dispatcher_risk_approval.py`, `tests/test_run_recovery.py`.
- Android: `GuardrailManager.kt`, `DangAiRepository.kt`, `GeminiModelManager.kt`, `GeminiModelRouter.kt`, `GeminiCapabilityResolver.kt`, `AppContainer.kt`, `ChatViewModel.kt`, `KnowledgeViewModel.kt`, and related tests in the uploaded archive.

## Safety

No live database changes, secret changes, worker activation, deployment, or merge was performed. The uploaded Android archive was read-only.
