# Phase 04 — RAG and Billing Readiness Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
This phase is a read-only source audit of the existing Knowledge/RAG and Billing modules. It does not replace either module, alter Supabase, change secrets, run purchases, activate n8n workflows, or deploy services. Existing implementation and migration history are preserved.

## 1. Knowledge / RAG — implementation findings

### Existing implementation confirmed
- The repository contains a complete knowledge package: API/contracts, extraction, ingestion, chunking, embeddings, language detection, malware scanning, PDF OCR, queue, worker, hybrid retrieval, reranking adapter, Supabase repository, and evaluation.
- Runtime construction wires a Supabase knowledge repository, ingestion queue/worker, Google Gemini embedding provider, language detector, and hybrid dense/lexical retrieval.
- The current schema/runtime contract is fixed at 1024 embedding dimensions. The runtime explicitly rejects any other configured dimension.
- The runtime requires a local tokenizer file, a configured ClamAV host, a Gemini API key, and non-empty OCR languages. It does not silently fall back when these prerequisites are missing.
- Default upload limit in the runtime factory is 10 MiB; expanded archive limit is 50 MiB; OCR page limit is 50. These are configurable within code-defined bounds.
- The ingestion worker requires server-side SUPABASE_URL and SUPABASE_SECRET_KEY. These values must remain server-only and must never be shipped in the mobile client.
- Hybrid search is wired with reranker=None in the current runtime factory. The reranker adapter exists, but this runtime factory does not enable it.

### Documentation/configuration drift
- docs/architecture/knowledge-runtime.md describes a TEI-compatible embedding endpoint (DANG_EMBEDDING_BASE_URL) and optional embedding API key.
- The inspected runtime_factory.py instead directly constructs GoogleGeminiEmbeddingProvider using GEMINI_API_KEY and DANG_GEMINI_EMBEDDING_MODEL. The two descriptions are not interchangeable. This is a material documentation/runtime mismatch.
- The docs mention tokenizer compatibility with the selected embedding model, while the actual factory uses the local tokenizer with the Google embedding provider. The exact tokenizer/model compatibility must be verified before enabling ingestion.
- Reranker configuration is documented, but the inspected factory sets reranker=None. Do not describe reranking as active in this runtime until the factory wiring and runtime configuration are verified.

### Capacity/release implications
- A 100-page document capability is not established by the current defaults: OCR defaults to 50 pages and upload size defaults to 10 MiB. A 100-page requirement needs controlled tests with representative PDF/DOCX/XLSX/PPTX/image files, file-size limits, archive expansion limits, OCR timeouts, memory/CPU, and queue recovery.
- No live end-to-end ingestion/retrieval benchmark was run in this audit. Historical similarity scores must not be presented as current production acceptance evidence.
- Required release evidence: provisioned tokenizer and exact model compatibility; ClamAV reachable; OCR binaries and language packs present; Gemini credentials configured server-side; 1024-dimension embedding round-trip; private-storage/RLS test; worker lease/heartbeat/retry/dead-letter tests; multilingual retrieval evaluation; upload boundary and malware rejection tests.

### Minimal next action
Reconcile knowledge-runtime.md with the actual intended provider architecture (Google Gemini direct versus TEI-compatible service) in a documentation-only change after the owner confirms the intended canonical mode. Then add an environment preflight/readiness check and execute controlled test fixtures in a non-production environment. Do not change the live schema or existing ingestion pipeline as part of this audit.

## 2. Billing / financial model — implementation findings

### Existing implementation confirmed
- Billing API exposes active plans, usage recording, organization subscription lookup, Google Play account binding, Google Play purchase activation, and ledger history.
- Usage request accepts a positive quantity and category, but not a client-supplied price or currency. The service resolves rates server-side.
- Usage writes return usage record and ledger identifiers, amount in minor units, currency, and replay status.
- API routes authenticate the Supabase user and verify active organization membership; purchase activation has an additional owner/admin authorization check.
- Google Play verifier checks package identity, product ID, organization obfuscated account binding, subscription line item, expiry, and subscription state.
- Raw purchase tokens are used for outbound verification and are not intended to be persisted/logged. Provider subscription references are hashed.
- Pending subscription state maps to PENDING; API documentation says pending purchases do not grant paid access and must not be acknowledged until payment completes.
- RTDN processor resolves an existing organization binding, re-fetches authoritative Play state, and applies an ordered database RPC. It does not trust the notification payload as the final subscription state.
- Mobile billing contract explicitly warns that code presence is not proof of production Google Play readiness.

### Release blockers not proven by source audit
- Actual Play Console package/product mapping and product activation.
- Production service-account credentials and required Android Publisher permissions.
- Pub/Sub topic/subscription and RTDN OIDC audience/identity configuration.
- Real Google Play sandbox lifecycle test: pending → purchased/active, renewal, cancellation, grace period, hold, expiry, revoke, duplicate and out-of-order notifications.
- End-to-end reconciliation of subscription entitlement, usage metering, ledger, refund/credit/adjustment, and provider cost records.
- Store-policy/legal readiness and account deletion user experience are separate release gates.

### Minimal next action
Keep current Billing API, verifier, RTDN processor, migrations and ledger intact. Build a non-production acceptance matrix and verify each lifecycle transition against Google Play Sandbox and a disposable organization. Do not run real-money purchases or alter production provider configuration without explicit approval.

## 3. Mobile client integration status
Only one repository was visible to the connected GitHub account during this audit: ata205080-design/dang-core. No separate Android/mobile client repository was available to inspect. Therefore, this audit cannot confirm that the mobile app consumes these billing and knowledge contracts correctly, nor can it establish whether legacy Neon conversation routes have active callers.

## 4. Phase 04 gate

| Area | Source-level status | Production status |
|---|---|---|
| RAG ingestion/retrieval modules | Present | Not proven end-to-end |
| RAG security prerequisites | ClamAV/OCR/tokenizer enforced by runtime | Environment readiness unverified |
| Embedding provider configuration | Gemini direct in factory | Docs drift; canonical mode needs confirmation |
| Reranker | Adapter exists; factory passes None | Not active in inspected factory |
| 100-page document support | Not established; defaults are 50 OCR pages / 10 MiB | Not accepted |
| Billing APIs and ledger | Present | Not production transaction proof |
| Google Play verification | Implemented in source | External credentials/configuration unverified |
| RTDN processing | Implemented in source | Pub/Sub OIDC delivery unverified |
| Mobile integration | No separate client repo visible | Unverified |

## 5. Explicit preservation constraints
- Do not replace Supabase, n8n, RAG, Gateway/Guardrails, Billing, or the financial ledger.
- Do not synthesize missing historical migrations from the live database.
- Do not expose Supabase secret/service-role keys, Google service-account JSON, purchase tokens, HMAC secrets, or n8n credentials.
- Do not enable/publish workflows, change production bindings, deploy Workers, apply canonical migrations, or merge pull requests without separate explicit approval.

## Outcome
Phase 04 is an evidence-based audit and release-gate update only. No runtime code, production service, database, credential, workflow activation, or purchase state was changed.
