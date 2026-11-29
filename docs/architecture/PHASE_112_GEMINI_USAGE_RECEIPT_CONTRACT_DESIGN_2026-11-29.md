# Phase 112 — Gemini Usage Receipt Contract Design

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: provider-contract design only; no provider call, code, workflow, billing, or database change.

## Objective

Define the exact source fields and validation boundary for capturing Gemini model usage, building on Phase 111. This is not permission to enable charges or to infer rates.

## Authoritative provider evidence

Google's GenerateContent response documents a `usageMetadata` object containing request and response token metrics. Depending on the API surface/model, documented fields include:
- `promptTokenCount`
- `candidatesTokenCount`
- `totalTokenCount`
- `cachedContentTokenCount`
- `thoughtsTokenCount`
- `toolUsePromptTokenCount`
- modality-specific token detail arrays
- `trafficType` on the Google Cloud Gemini Enterprise Agent Platform response surface.

Google documents `modelVersion` and `responseId` in the GenerateContent response shape for the relevant inference surface. The actual configured API surface must be captured explicitly; Gemini Developer API and Vertex/Enterprise Agent Platform fields are not interchangeable assumptions.

Official references:
- Google Cloud GenerateContentResponse / UsageMetadata: https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rest/v1/GenerateContentResponse
- Google Gemini inference response reference: https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/inference
- Google Gemini API content-generation reference (response body and streaming envelope): https://ai.google.dev/api/generate-content
- Google Gen AI SDK UsageMetadata reference: https://googleapis.github.io/js-genai/release_docs/interfaces/types.UsageMetadata.html

## Proposed normalized receipt

The trusted backend should normalize provider-returned usage into a strict internal record. The provider response is evidence only after it has been received over the configured authenticated provider adapter and bound to the server-generated request identity.

Required identity:
- schema_version;
- evidence_id (server-generated);
- issuer = `google`;
- api_surface (exact configured surface, e.g. Gemini Developer API or Vertex/Enterprise Agent Platform);
- server-generated request_id and execution_id;
- organization_id and user_id from authenticated request context;
- provider model ID returned/confirmed by provider;
- provider response_id, where supplied;
- received_at and provider response timestamp where supplied.

Usage fields:
- prompt_token_count;
- candidates_token_count;
- total_token_count;
- cached_content_token_count (optional);
- thoughts_token_count (optional);
- tool_use_prompt_token_count (optional);
- modality token details (optional);
- traffic_type/service tier (optional and surface-specific).

Validation:
- counts must be non-negative integers;
- total must be internally consistent with the fields defined by the exact API surface; do not silently substitute missing values;
- model ID must match the model actually dispatched or an explicitly documented provider alias;
- request/execution/tenant binding must come from trusted backend state, never from model text or client payload;
- provider response ID must be unique within the applicable provider scope where the API supports it;
- missing usage metadata, malformed counts, mismatched model, or ambiguous response is `pending_reconciliation` or `quarantined`, never an estimated billable amount;
- do not store prompt text, generated content, API keys, OAuth tokens, or raw connector secrets in the receipt.

## Streaming-specific rule

For streaming generation, do not bill from intermediate chunks. Capture the final aggregated response/usage metadata after the stream is fully consumed, using the SDK/API's documented final-response mechanism. If the stream terminates without a final response or usable usage metadata, keep the request pending for reconciliation. Do not retry the model call merely to obtain usage metadata.

## Important distinction: usage receipt is not a price

A verified token receipt proves reported usage, not the monetary amount owed by a tenant. Before any customer charge, the platform still needs:
- the correct API surface and model pricing schedule;
- input/output/thought/cache/tool-use category treatment where pricing distinguishes them;
- currency and effective date;
- discounts, free tiers, provisioned throughput, or other billing mode treatment;
- a versioned rate catalog and customer disclosure.

Do not multiply total tokens by one generic rate. Do not assume the provider's `totalTokenCount` is a single uniformly priced unit. No rate or currency is created in this phase.

## Mapping to existing DANG components

- WF-013 Model Router: remains responsible for model selection and policy. It is not the receipt source.
- Gemini model node in WF-013: potential provider call boundary, but its actual returned usage metadata shape must be verified in a controlled test before relying on it.
- WF-016 Token & Usage Tracker: intended place for orchestration/reporting of usage, but currently `SCAFFOLD_ONLY`; do not treat it as implemented.
- Backend BillingService: remains the sole billing authority and continues to use the authenticated `record_billing_usage` RPC.
- Dispatcher / AgentCore: should receive only a normalized, verified usage record through an explicit port; do not pass credentials into model prompts, tool payloads, TrustedExecutionContext, logs, or traces.

## Controlled verification gate

Before implementation or charging:
1. Confirm the exact Gemini API surface used by the n8n model node and its credential type.
2. In an isolated, explicitly approved test environment, make one low-cost controlled inference only if the user separately authorizes a real provider call.
3. Inspect the sanitized final response for response ID, model version, and usage metadata. Do not retain prompt/response content in billing records.
4. Verify whether the n8n node exposes raw provider usage metadata or drops it; if it drops fields, add a dedicated backend/provider adapter rather than guessing from LangChain token estimates.
5. Test missing/malformed usage metadata, stream termination, model mismatch, tenant mismatch, duplicate response, and provider error.
6. Establish the correct active model/API-surface rate catalog and durable reconciliation before any debit.

## Gate result

**Ready for adapter implementation planning; not ready for provider usage charging.** The provider contract is documented, but the currently inspected n8n execution evidence did not include a real Gemini model call or usage receipt. WF-016 remains a scaffold. The n8n model node's exposed usage shape is not yet verified.

## Change boundary

No application code, tests, migration, database, pricing catalog, provider call, n8n workflow, Cloudflare Worker, Neon project, secret, payment setting, deployment, PR merge, or default branch was changed.
