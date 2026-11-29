# Phase 113 — Gemini Provider Usage Receipt Capture

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source-level implementation on the safe branch; no billing or runtime activation.

## Scope correction from Phase 112

The Phase 112 design correctly identified that n8n WF-013 usage capture was unverified, but a deeper backend source inspection found an existing direct Gemini API adapter in `apps/api/src/dang/providers/gemini.py`. This is the preferred source for provider-reported token usage; no parallel Gemini caller is needed.

## Existing gap

Before this phase:
- `GeminiProvider.generate()` extracted only `promptTokenCount` and `candidatesTokenCount` into `GenerationResponse.input_tokens/output_tokens`.
- It discarded provider `responseId`, `modelVersion`, `totalTokenCount`, cached token count, thought token count, tool-use prompt token count, and traffic type.
- Missing or malformed usage metadata silently became `None` through the generic helper.
- The planner and final responder consume generated content and do not forward usage to billing.
- No billing call was added in this phase.

## Implemented source changes

### 1. Provider usage contract

File: `apps/api/src/dang/providers/contracts.py`

Added immutable `ProviderUsageReceipt`:
- status: `verified`, `missing`, `incomplete`, or `invalid`;
- provider response ID and provider-reported model version;
- prompt, candidate, total, cached, thoughts, and tool-use prompt token counts;
- traffic type.

Validation:
- token counts must be non-negative integers (booleans are not accepted as integers);
- a verified receipt requires prompt, candidate, and total counts;
- total cannot be smaller than the sum of reported prompt/candidate/tool-use/thought components.

Added optional `GenerationResponse.usage_receipt`. Existing `input_tokens`, `output_tokens`, and `finish_reason` remain intact for compatibility with existing adapters and callers.

### 2. Gemini provider extraction

File: `apps/api/src/dang/providers/gemini.py`

The existing Gemini generateContent adapter now:
- captures `responseId` and `modelVersion`;
- extracts documented `usageMetadata` fields;
- classifies absent metadata as `missing`;
- classifies partial metadata as `incomplete`;
- classifies malformed counts or inconsistent totals as `invalid`;
- classifies complete internally consistent counts as `verified`;
- preserves successful generated content even when usage metadata is absent/invalid, but such a receipt is not chargeable.

The API key is not copied into the receipt. Prompt/response text is not copied into the receipt.

### 3. Regression coverage

File: `tests/test_llm_providers.py`

Extended Gemini adapter tests to assert provider response ID, model version, prompt/output/total token capture, and the verified state.

Added parameterized tests for:
- missing usage metadata;
- incomplete usage metadata;
- inconsistent total;
- complete valid usage metadata;
- boolean masquerading as an integer token count.

The tests use `httpx.MockTransport`; no real Gemini API call or provider spend is made.

## Source revisions and fetch-back verification

- `contracts.py`: commit `fb8bc963330e056f9e9f64baa99f419a3b65205a`; fetched blob `47f7243a117dab7b56af452694c8341b9a7dbc0a`.
- `gemini.py`: commit `73a8da02409f7f5ff0be58f10d8a45f56644f1c5`; fetched blob `8af15bd129c8f19aec39789d9fa9af906dd0ff5f`.
- `test_llm_providers.py`: commit `1aaf6b3f021cde6d70b673eba3de0498a86d9830`; fetched blob `223636735cb695535417bced44a941d5bafc840b`.

All three changed files were fetched back from the target branch and the expected additions were verified.

## Test and CI status

- Tests were added but not executed in this environment.
- GitHub combined commit statuses returned an empty list.
- No workflow runs were associated with the commit through the PR-run query.
- Therefore this phase is **source-implemented, not test-passed**. Do not claim CI or test success.

## Remaining integration gap

The new receipt is currently attached to the provider response only. It is not yet:
- bound to a tenant/user/request/execution identity;
- persisted to a durable usage evidence/reconciliation store;
- forwarded through Planner/Responder/AgentCore;
- connected to BillingService or `record_billing_usage`;
- priced using a verified active model/API-surface rate.

Do not debit users from this receipt until identity binding, durable reconciliation, the active rate catalog, and the full no-double-charge test suite are complete.

## Next safe step

Phase 114 should design and implement a non-billing usage event propagation path that binds each provider receipt to the authenticated DANG request and preserves it across planner/responder calls, without adding schema or invoking BillingService. Once canonical migration recovery and pricing are complete, a separate gate can consider durable persistence and customer charging.

## Change boundary

No database, migration, Supabase, n8n, Cloudflare, Neon, payment, pricing, secret, production deployment, PR merge, or default branch was changed. No provider call or customer charge was made.
