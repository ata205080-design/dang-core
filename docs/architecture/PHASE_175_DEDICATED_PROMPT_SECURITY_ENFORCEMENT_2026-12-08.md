# Phase 175 — Dedicated Prompt Security Enforcement

Date: 2026-12-08
Branch: 'feat/dang-durable-runtime-wiring'
Pull request: #33 (Draft; not merged)

## Goal

Preserve the existing Android two-stage security design while ensuring a caller cannot bypass prompt security by invoking the FastAPI Agent endpoint directly.

## Backend implementation

- Added 'dang.guardrails.prompt_security.GeminiPromptSecurityGuard'.
- Stage 1 performs NFKC normalization, zero-width/bidi removal, Arabic/Persian character normalization, diacritic removal, whitespace normalization, and English/Persian prompt-injection phrase checks. Generic discussion terms such as 'system prompt', 'bypass', or 'data exfiltration' are not treated as attacks by themselves; the local filter matches direct override/extraction commands to reduce false positives.
- Stage 2 sends the original user message to an isolated Gemini provider with task 'security', temperature 0, and a 16-token output ceiling.
- Only the exact normalized response 'SAFE' is accepted. 'BLOCKED', extra text, empty/ambiguous output, or provider failure is rejected.
- Runtime creates a separate provider identity 'gemini_security', fixed to 'gemini-3.5-flash-lite', with only the 'security' task enabled.
- The security route permits only 'gemini_security'; fallback is disabled. It cannot fall back to the general Gemini model, OpenAI-compatible providers, or Ollama.
- Production Agent Core requires the classifier. Missing key/configuration or local-only policy conflicts fail startup rather than silently disabling security.
- Agent Core calls the classifier before Knowledge search/RAG, planning, or tool dispatch. Security usage is recorded in the harness counters.
- A blocked prompt transitions the harness to rejected/blocked; classifier unavailability transitions it to failed. API responses are 403 and 503 respectively.
- Existing deterministic 'GuardrailEngine', tool authorization, RBAC, approval gates, RLS, and durable recovery remain unchanged and independently enforced.

## Configuration

- 'DANG_LLM_GEMINI_SECURITY_MODEL=gemini-3.5-flash-lite' (any other value is rejected).
- 'DANG_LLM_GEMINI_SECURITY_API_KEY' is optional; the existing 'DANG_LLM_GEMINI_API_KEY' is used when the dedicated key is not supplied.
- 'DANG_LLM_ALLOW_CLOUD=true' is required for this dedicated cloud classifier.
- Requests marked 'restricted' are not sent to cloud providers by the shared router; with no eligible local security provider, the request fails closed.

## Android source review and patch artifact

The separate Android source archive was inspected read-only. The existing classifier chain is present and wired before Chat and Knowledge RAG calls. Two client hardening issues were corrected in a separate output archive (the uploaded original was not modified):

1. 'GuardrailManager' now accepts only the exact classifier verdict 'SAFE'; phrases containing 'SAFE' are rejected.
2. 'GeminiCapabilityResolver' now permits 'SECURITY_EVALUATION' only on 'gemini-3.5-flash-lite'; a main-model override is rejected.
3. The local blocklist was narrowed to direct attack phrases (for example, 'bypass security controls') instead of broad terms such as 'system prompt' or 'bypass'. A regression test verifies benign security discussion remains allowed.
4. Android regression tests were updated to cover the exact SAFE verdict, the dedicated model restriction, and benign-vs-directive local filtering.

The hardened archive is available as `DANG_crystal_hero_ui_hardened.zip`. It contains the same 350 original entries, with four source/test files changed. The uploaded original archive was not overwritten. The Gradle unit-test run could not start because the wrapper distribution (Gradle 9.3.1) is not cached; even the offline attempt tried to reach 'services.gradle.org' and failed with 'UnknownHostException'. No Android compile/test pass is claimed. The original uploaded archive remains unchanged.

## Backend verification evidence

Verified code commit: '4617adbd5ac28936cbee08258a00ae46e4bd39ed'

- Full Python suite: **896 passed**, 2 warnings.
- Focused operation tests: **63 passed**.
- Ruff: all checks passed.
- Baseline replay: success.
- Squid egress proxy runtime: success.
- Python Quality run: https://github.com/ata205080-design/dang-core/actions/runs/48037908800
- Squid runtime run: https://github.com/ata205080-design/dang-core/actions/runs/48037908780

The current PR head after the documentation update also has all three checks green. PR #33 remains Draft and unmerged.

## Safety

No live Supabase mutation or migration, no secrets changed, no worker/scheduler activation, no deployment, and no merge.
