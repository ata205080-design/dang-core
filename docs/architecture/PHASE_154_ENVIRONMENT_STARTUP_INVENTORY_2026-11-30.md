# Phase 154 — Environment and Startup Dependency Inventory

Date: 2026-11-30
Status: **Inventory in progress — bounded scheduler-settings centralization implemented; full inventory and test gate remain open**

## Scope and safety

This phase inventories environment-variable consumers and startup dependencies before expanding `core/config.py`. It is intentionally read-only with respect to runtime configuration: no environment names, defaults, feature flags, secret values, or service activation behavior are changed.

- Backend repository only.
- Preserve current feature-flag defaults and parsing semantics.
- Never print or commit secret values.
- Do not move all `os.getenv` calls in one bulk rewrite.
- Keep optional workers, audio, remote egress, and integrations disabled unless their existing explicit opt-in is satisfied.
- No production database writes, migration application, deployment, external integration activation, or live provider calls.

## Verified baseline

- Repository: `ata205080-design/dang-core`
- Branch: `feature/backend-architecture-alignment`
- Initial audited head: `c8742be7c52774d604176802a55dc3d97d5f950d`
- PR #7 remains Draft and unmerged.
- `.env.example` contains settings across Supabase, AgentCore and legacy external integrations, egress, Harness budgets, LLM providers, embeddings, knowledge ingestion, OCR, ClamAV, operation/knowledge workers, API binding, and Google audio.
- `core/config.py` explicitly documents that its current Settings model covers only settings read by the FastAPI application factory. It is not yet the repository-wide configuration source of truth.

## Initial consumer inventory

The following modules were read at the audited head. This table records confirmed consumers, not an exhaustive list of every environment access in the repository.

| Consumer | Confirmed settings / behavior |
|---|---|
| `core/config.py` | Supabase URL/server secret; recovery enablement and webhook credentials; legacy external observer endpoint/key; recovery batch/concurrency/worker ID; knowledge/audio/AgentCore/conversation-memory/operation-scheduler/knowledge-worker flags; operation-worker key; egress enforcement/proxy URL |
| `core/runtime_factory.py` | Harness wall-time, step, tool-call, model-call, token and estimated-cost budgets; usage/cost metadata requirements; dynamic API/MCP target JSON; dynamically named API/MCP secret variables; supported languages; LLM output tokens; Gemini/OpenAI-compatible/Ollama provider settings; local/cloud model policy |
| `knowledge/runtime_factory.py` | Embedding provider, API key, base URL, dimensions, batch size; tokenizer path; chunk size/overlap; upload/expanded-byte limits; ClamAV host/port/timeout; OCR engine/languages/timeouts/page/output/image limits and executable paths; reranker URL/key/TLS policy/batch; knowledge worker ID/lease/heartbeat/concurrency |
| `knowledge/embedding_server.py` | Local model directory/device/FP16; embedding service API key, max length, batch size, bind address, port and log level |
| `audio/runtime.py` | Google Cloud project/region; STT model and Chirp region; TTS model/region; Gemini API key/audio-understanding model; audio upload limit |
| `tools/egress_policy.py` | Egress enforcement flag and explicit HTTP(S) proxy URL with port validation |
| `tools/operation_scheduler.py` | Scheduler enablement, worker enablement dependency, interval and batch size |

## Confirmed configuration drift / gaps

1. `.env.example` documents `DANG_OPERATION_WORKER_ENABLED`, `DANG_OPERATION_WORKER_ID`, and operation scheduler interval/batch settings. The current `Settings` model includes the scheduler flag and worker webhook key but does not yet model all worker settings.
2. `.env.example` documents `legacy webhook URL setting` and `legacy webhook shared-secret setting`; current `Settings` also has recovery-specific `legacy observer base URL`, `legacy observer API key`, and `DANG_RECOVERY_WEBHOOK_KEY`. These represent distinct integration contracts and must not be silently aliased.
3. `.env.example` documents Harness budgets and model-provider configuration, while those values are currently consumed by runtime factories outside `core/config.py`.
4. `.env.example` sets `DANG_KNOWLEDGE_ENABLED=true`, but the Settings model default is false. Effective runtime behavior depends on the actual environment; this is not permission to change either default.
5. Some runtime values are optional or dynamically named (for example `DANG_API_SECRET_<NAME>` and `DANG_MCP_SECRET_<NAME>`). Their validation and secret-redaction behavior need explicit tests before centralization.
6. The current egress enforcement default remains false. Do not turn it on as part of configuration refactoring.

## Next audit work (must finish before settings migration)

- Scan every Python module and worker entrypoint for `os.getenv`, `os.environ`, `environ[]`, subprocess environment use, and third-party settings loaders.
- Reconcile every consumed name against `.env.example`, including defaults, type/range checks, secret classification, and feature dependencies.
- Inspect startup/lifespan construction order and identify which settings are evaluated at import time, app construction, lifespan startup, worker startup, or per request.
- Identify duplicate names, stale example entries, missing example entries, and settings whose defaults differ across consumers.
- Add table-driven tests for parsing compatibility, invalid values, secret redaction, conditional requirements, and disabled-by-default behavior.
- Only then expand `core/config.py` in small bounded groups, migrating one consumer at a time.

## Exit criteria

Phase 154 is complete only when the repository-wide scan and reconciliation are documented, every runtime setting has an identified owner and lifecycle, and the inventory is reviewed against tests. This document alone does not complete the phase and does not authorize a bulk settings migration.

## Current gate

**OPEN — audit incomplete.** No code behavior was changed in this phase record. PR #7 must remain Draft until the source audit, targeted tests, full Ruff/pytest, and runner-backed CI are verified.


## Bounded implementation update

After confirming the exact consumers, the operation scheduler's two runtime limits were moved into the existing validated `Settings` snapshot:

- `DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS`: default 5, allowed range 1–300.
- `DANG_OPERATION_SCHEDULER_BATCH_SIZE`: default 25, allowed range 1–100.

The FastAPI app now passes these validated values into `build_operation_scheduler`; that module no longer reads these two values directly from process environment. The scheduler remains opt-in, and its worker requirement is unchanged. The `.env.example` values and defaults remain aligned.

Tests were added to `tests/test_core_config.py` for defaults, valid configured values, invalid integers, and both bounds. **These tests have been authored but have not yet been executed in this environment.** No test pass is claimed.

## Remaining Phase 154 work

1. Complete a repository-wide environment consumer scan, including worker entrypoints, API/MCP target configuration, model providers, knowledge/OCR/ClamAV, embedding server, and audio.
2. Centralize additional settings in small batches only after each consumer and its parsing semantics are verified.
3. Add startup dependency validation without enabling optional services or changing defaults.
4. Run the focused config/scheduler/app tests, then the full Python quality suite.
5. Reconcile `.env.example` against the actual Settings model and all remaining consumers.

## Explicitly not changed

- Recovery-specific `legacy observer base URL` / `legacy observer API key` remain distinct from AgentCore's `legacy webhook URL setting` / `legacy webhook shared-secret setting`.
- Knowledge enablement defaults were not changed.
- Egress acknowledgement remains opt-in and does not prove proxy enforcement.
- Dynamic API/MCP secret lookup remains server-side and is not copied into logs or this inventory.
- Durable Run creation/checkpoint integration remains a separate unresolved execution-lifecycle gate.


## Validation follow-up

The first test draft expected invalid scheduler limits to fail during `get_settings()`. A review found that the initial range checks were only in the explicit runtime-requirements method, so they would not satisfy that contract. A field validator was added to reject out-of-range values while constructing `Settings`; runtime validation retains its defensive checks. This correction is committed, but execution of the Python tests is still pending.

A GitHub Actions run associated with the latest Phase 154 update reported a failed Squid Egress Proxy Runtime job. The job-step endpoint returned no steps and the log endpoint returned `BlobNotFound`, so there is no usable evidence to attribute the failure to code or runner infrastructure. It is not counted as a Python test result and does not establish a passing CI gate.


## Operation worker configuration centralization

A second bounded batch moved the native operation worker's enablement, worker ID, and webhook secret into `Settings`. The strict boolean flag is validated centrally; the secret remains a `SecretStr`. `create_app` passes the same settings snapshot into `build_agent_core_runtime`, which now uses it for worker construction rather than independently reading those three environment variables. Existing disabled-by-default behavior and the 32-character secret requirement remain unchanged. Focused tests cover the default, strict flag parsing, configured worker ID, and secret representation redaction; they are authored but not yet executed.


## Knowledge scheduler configuration centralization

The API-managed knowledge scheduler now receives its interval and batch limit from the validated `Settings` snapshot, matching the operation scheduler pattern. The scheduler no longer reads process environment directly. Bounds are interval 1–300 seconds and batch size 1–50; defaults preserve the scheduler's prior fallback values (5 seconds and 10 items). The `.env.example` still explicitly sets a batch size of 4, so that configured value remains effective. Focused Settings tests and a new scheduler unit-test module were added; neither has been executed yet.

The standalone `knowledge.worker_main` remains a separate process contract. Its polling delay and standalone batch default are not silently aliased to API scheduler settings in this pass. Further worker-specific centralization requires reconciling those two execution modes and their existing `.env.example` values first.


## Egress startup gate configuration centralization

The API's recovery and Agent Core startup paths now pass `DANG_EGRESS_POLICY_ENFORCED` and `DANG_EGRESS_PROXY_URL` from the already validated `Settings` snapshot into the egress acknowledgement gate. The gate retains its no-argument environment fallback for standalone callers and existing tests. Explicit settings take precedence over ambient process environment. This does **not** prove that Squid is running or enforcing policy; Phase 152's practical proxy validation remains open. Tests were added for explicit settings precedence and fail-closed behavior, but have not yet been executed.


## Standalone knowledge worker startup

The standalone `knowledge.worker_main` entrypoint now obtains Supabase URL/server secret and its polling interval from `get_settings()`. `DANG_KNOWLEDGE_WORKER_POLL_SECONDS` is centrally parsed as a float and bounded to 0.1–60 seconds (default 2.0). The standalone worker's batch-size parser and `LOG_LEVEL` remain local pending reconciliation of the differing standalone-worker and API-scheduler batch defaults. Tests were added for the polling interval boundaries and configured value; execution remains pending.


## Latest CI evidence and retry

For commit `f994e5298d55823c3fa3ab2d14bbc343107e54ab`, both the Python Quality and Squid Egress Proxy Runtime workflows initially reported `failure`. Their job-step summaries were empty and the log download returned `BlobNotFound`, so the failure cause is not attributable from available evidence. Both failed jobs were explicitly re-run; the rerun was queued at the time this note was written. No green CI result is claimed.


## Security correction — strict egress attestation parsing

When egress configuration was wired through Pydantic Settings, its permissive boolean coercion could have treated values such as `yes` or `1` as an enabled attestation, unlike the original egress gate's exact-`true` contract. `DANG_EGRESS_POLICY_ENFORCED` is now included in the strict boolean validator, and tests cover ambiguous values plus exact `true`. This preserves fail-closed semantics. Tests are authored but not yet executed.


## Compatibility review

The operation worker ID default was checked against the pre-centralization runtime factory. Its previous fallback was `dang-operation-worker`; the centralized `Settings` default has been corrected to preserve that exact fallback. The `.env.example` continues to explicitly set `dang-operation-worker-01`, so deployments loading that example retain their explicit configured value. No runtime identity behavior is intentionally changed by centralization.


## Harness budget configuration centralization

The existing Harness budget contract has now been moved into the same validated `Settings` snapshot: wall time, steps, tool calls, model calls, total tokens, estimated cost (micro-USD), and the usage/cost metadata requirements. The existing defaults and bounds were preserved. `build_harness_policy_from_environment` now accepts an optional Settings snapshot (and retains its no-argument compatibility path), and Agent Core passes its already-loaded snapshot into the policy builder. Strict `true`/`false` parsing is preserved for both metadata flags. Tests were added for defaults, configured values, all budget bounds, invalid numeric input, and strict metadata flags; execution remains pending.


## legacy webhook and tenant-scoped API/MCP configuration snapshot

The central Settings snapshot now includes the legacy execution webhook URL and shared secret, API/MCP target JSON definitions, and a server-only dynamic-secret map restricted to `DANG_API_SECRET_*` and `DANG_MCP_SECRET_*`. Dynamic values are wrapped in `SecretStr`, excluded from Settings representation, and can only be read through `get_dynamic_secret()` after namespace validation. API/MCP target builders accept an injected Settings snapshot and no longer read target JSON or target secrets directly from ambient process environment. Agent Core passes its shared Settings snapshot to both builders and reads the legacy webhook credentials from that same snapshot. Tests cover namespace filtering, secret redaction, and constructing targets after the process environment has been cleared. These tests have not yet been executed.

Remaining direct environment consumers are still visible in the audit: model-provider routing in `core/runtime_factory.py`; knowledge embedding, OCR, ClamAV and reranker setup in `knowledge/runtime_factory.py`; audio provider setup in `audio/runtime.py`; and standalone embedding-server bind/model settings in `knowledge/embedding_server.py`. The current Phase 154 scope remains incomplete until those contracts and their tests are reconciled. Dynamic secrets are intentionally loaded only for the explicit managed API/MCP namespaces; arbitrary environment names are not captured.


## LLM provider and routing configuration centralization

The model router now accepts the same validated `Settings` snapshot as Agent Core and no longer reads model-routing values directly from process environment. Centralized fields cover enabled languages, output-token ceiling, Gemini model selection and preview opt-in, Gemini/OpenAI-compatible/Ollama endpoints and credentials, per-provider input/output pricing, and local/cloud/preferred/allowed provider policy. Provider credentials use `SecretStr`; numeric output-token bounds and strict boolean policy flags are validated centrally. Existing environment names, Gemini legacy-key/model fallback, default provider ordering, and routing defaults are preserved. Focused tests were added for bounds, strict flags, secret representation, pricing and an injected-snapshot test that clears the environment after loading Settings. Execution is still pending.


## Knowledge ingestion, OCR, embedding and reranker configuration centralization

The Knowledge runtime factory now accepts the validated Settings snapshot and no longer reads process environment directly. Centralized fields cover embedding provider/endpoint/key/transport opt-in/dimensions/batch size, tokenizer and chunk limits, upload and archive expansion limits, ClamAV host/port/timeout, OCR engine/languages/timeouts/output/pages/DPI/image-pixel limits and binary paths, Gemini embedding/language models, reranker endpoint/key/transport opt-in/batch size, and knowledge worker identity/lease/heartbeat/concurrency. Existing defaults and environment variable names are retained. The FastAPI app passes its startup snapshot into `build_knowledge_runtime`; the standalone `worker_main` still has a separate process-level batch-size and `LOG_LEVEL` contract which is not silently changed here. Tests were updated to validate central parsing and bounds; execution remains pending.


## Google audio runtime configuration centralization

The Google audio runtime now accepts the API startup Settings snapshot rather than reading process environment directly. Centralized values include Google Cloud project/region, Chirp region, Cloud TTS region, STT/TTS/understanding model IDs, and the 1 KiB–14 MiB audio upload bound. Gemini keys are reused from the same `SecretStr` settings already used by the model router. FastAPI passes the same Settings object into audio runtime construction. Focused tests cover missing project/region and configuration bounds; execution remains pending.


## Local embedding server and process logging

The standalone local embedding server now receives its model directory, device, FP16 policy, maximum sequence length, inference batch size, bind address and port from validated Settings. Its service API key is read from the same `SecretStr` setting used by the Knowledge runtime. The standalone knowledge worker and embedding server also use the centrally validated `LOG_LEVEL` value. The standalone worker's batch-size override remains a distinct compatibility item because its historic default differs from the API scheduler's default. Tests were added for embedding server setting bounds and injected startup configuration; execution remains pending.


## Standalone worker batch compatibility and remaining direct environment access

The standalone knowledge worker now consumes the validated Settings snapshot for Supabase credentials, runtime construction, polling interval, process log level and batch size. A dedicated settings field with the same environment alias preserves its historic default batch of 4, while the API-managed scheduler retains its historic default of 10; an explicit `DANG_KNOWLEDGE_WORKER_BATCH_SIZE` value feeds both paths. The egress acknowledgement helper's no-argument compatibility path now also resolves through `get_settings()` rather than reading `os.getenv` directly. `.env.example` has been updated with newly centralized provider, OCR, embedding-server, audio-model and logging values.

At this point, the audited runtime factories and startup modules no longer read environment variables directly, except `get_settings()` itself which deliberately captures only the managed `DANG_API_SECRET_*` and `DANG_MCP_SECRET_*` names, plus any other package modules not yet included in the source-wide audit. The source-wide audit is not yet complete and no tests or CI checks are claimed green.


## Billing credentials, RTDN identity and model catalog settings

The API now stores its validated Settings snapshot on `app.state.settings` for request-scoped factories. Google Play subscription initialization reads the package name and service-account JSON from Settings, with the JSON held as `SecretStr`. RTDN receiver/processor initialization reads the configured OIDC audience, expected service-account email, package name and service-account JSON from the same snapshot. The Google model catalog API also uses the snapshot for Gemini credentials, Cloud project, catalog region and preview-model policy. `.env.example` now documents the server-only Google Play settings. Tests cover settings parsing and secret redaction; the API-level suite has not yet been executed.


## Source-wide environment access audit — 2026-11-30

A repository-tree/blob scan covered all 135 Python modules under `apps/api/src/dang/` plus the three non-test Python scripts outside the package. The runtime modules that previously read environment directly have been moved to the central Settings snapshot: Core/LLM routing, API/MCP target definitions and namespaced secrets, legacy webhook gateway, Knowledge ingestion/OCR/embedding/reranker, audio, local embedding server, Google Play billing/RTDN, model catalog, operation/knowledge schedulers, standalone knowledge worker and egress policy. The only direct environment enumeration remaining in the application package is the deliberate allowlisted `os.environ` capture inside `get_settings()` for `DANG_API_SECRET_*` and `DANG_MCP_SECRET_*`. The separate concurrency test script reads `PGHOST`/`PGDATABASE` and forwards the environment to its disposable PostgreSQL subprocess; that is test harness configuration, not application runtime configuration. Deployment-level `DANG_API_BIND`/`DANG_API_PORT` remain external process-launch settings and are not consumed by the Python application factory.

The Python source audit is complete for the package tree as checked at this commit. This does not mean Phase 154 has passed: automated execution is still blocked by GitHub Actions jobs that fail without a step list and whose log downloads return `BlobNotFound`. The source/test changes remain unverified until a reproducible pytest + Ruff run succeeds. No phase freeze is authorized.


## FastAPI entrypoint and API router composition

The ASGI entrypoint `dang.main:create_app` is now an explicit typed FastAPI factory and remains side-effect-free on import. Deployment command: `uvicorn dang.main:create_app --factory`. This avoids constructing Supabase clients or validating production secrets during module import while retaining a conventional FastAPI factory lifecycle.

The versioned API router now has a single `build_api_v1_router()` composition function. It mounts the static health/audio/knowledge/billing/models/privacy/approval routers and injects the runtime-dependent agent, operation/action and recovery routers. `create_app()` now includes this composed router once; it no longer separately mounts those route factories. Each factory call returns a fresh router and does not mutate the module-level static router. Tests were added for endpoint preservation, duplicate HTTP method/path registration, repeated app construction and main factory delegation. CI has not provided usable test logs yet, so this wiring is implemented but not yet execution-verified.
