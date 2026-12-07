# DANG Commercial Readiness Gap Register

Date: 2026-11-29
Repository: ata205080-design/dang-core
Current working branch: feature/operation-ledger-outbox
Current branch HEAD at report creation: 9437c34ad1a14fe0d925ccb0787fae63c45f6e0a

## Current state

This repository is the DANG backend/core repository. The repository tree contains Python API/backend, database migrations, tests, and deployment documentation; it does not contain an Android/iOS/mobile client implementation. Client readiness must therefore be tracked in the separate client repository/project, not inferred from this backend.

## Work recorded in the current branch

- Phase 118: outbox lease-loss safety implementation and report.
- Phase 121: external integration provider decoupling audit and implementation gates.
- Phase 122: knowledge/RAG production readiness audit.
- Phase 123: billing and account privacy safety audit.
- Phase 124: Agent Core, memory, and product-mode audit.
- Phase 125: bounded JPG/JPEG/PNG OCR source implementation and regression coverage added; test execution remains unverified.
- Phase 126: provider-neutral registry/executor injection seam; default Supabase+external integration provider path preserved.
- Phase 127: allowlisted provider target, fail-closed router and durable target binding; concrete non-external integration provider adapters and DB-backed provider configuration remain outstanding.
- Phase 128: CI baseline-migration check now runs in strict mode and has unit coverage; latest observed run still failed without job-step details.
- Phase 129: Tesseract image/PDF OCR output is file-backed and read with a strict byte cap; option-like language arguments are rejected; scanned-PDF page calls respect the remaining document deadline. Test execution remains unverified.
- PPTX support: added bounded PowerPoint slide text/table extraction, declared python-pptx dependency, and added two focused tests. Source files were fetched back from GitHub to verify the changes.

## Launch blockers

| Area | Current evidence | Release gate |
|---|---|---|
| Database source chain | Seven canonical historical baseline SQL files are missing; migration reconciliation records 33 feature migrations | Recover exact seven source files; replay full chain on disposable DB; validate RLS/RPCs |
| Tool execution | Phases 133–137 make the registry provider-aware, preserve external integration provider when configured but remove it as a startup dependency, and add tenant-scoped API/MCP adapters. MCP uses server-owned target refs and DANG-tool-to-remote-tool bindings, bounded JSON-RPC initialize/list/call over JSON or SSE POST responses, remote input-schema validation with structural limits, cumulative bounded pagination, session validation, and ambiguous-outcome quarantine. API and Local now accept durable contract `1.2`. | Enforce production egress network policy against DNS rebinding; add GET-based server event streams/progress delivery and OAuth/per-user delegated authorization; validate live API/MCP idempotency and reconciliation; add database-backed connector lifecycle and OAuth, GET-based MCP event delivery, and end-to-end tenant isolation/approval/metering tests |
| Durable automation | Phase 143 adds a lease-fenced Harness checkpoint store and optional RecoveryWorker restore handoff; foreground AgentCore run creation and a production resume handler remain unwired | Recover canonical baseline SQL; create runs, persist sanitized plan/cursor state, wire lease lifecycle and prove restart-safe multi-step continuation |
| Personal assistant | Public Agent API requires organization_id and active membership | Add separately authorized personal scope without requiring organization membership |
| Assistant modes | Personal assistant, customer responder and combined mode are not explicit server-owned modes in reviewed API | Add server-owned assistant profile/mode policy |
| Model preferences | Provider policy is environment-driven in reviewed runtime factory | Add trusted user/tenant model policy and local-only controls |
| Knowledge formats | PDF, DOCX, XLSX, CSV, TXT, Markdown, HTML and PPTX extraction; JPG/JPEG/PNG OCR source; Tesseract output byte caps and argument validation added | Run extractor/OCR tests and verify Tesseract language packs/runtime in CI and staging |
| Knowledge scale | 10 MiB default upload; 50-page default PDF OCR; image OCR capped at 20M pixels by default and 2 MiB OCR output; no 100-page benchmark evidence | Run representative 100-page digital/scanned tests and image memory/latency benchmarks |
| Billing | Google Play verification and RTDN source paths exist | Validate exact SQL functions, RLS, Play staging lifecycle, duplicate/replay and refund/cancel cases |
| Account deletion | Inventory-first executor and ten resource groups exist in code manifest | Reconcile every resource against canonical schema, storage, billing, knowledge and retention duties |
| Workers | Knowledge worker has a polling entrypoint; operation worker has protected batch endpoint | Deploy/monitor each worker separately; operation worker needs an approved autonomous trigger |
| Mobile client | No mobile UI/client source in this repository | Integrate and release the separate mobile client against versioned API contracts |
| CI | Latest inspected Actions run 46369951616 concluded failure; job returned an empty step list and no log URL, so root cause is not identifiable | Restore runner/log visibility and obtain a real test/lint/SQL run before merge |

## Safe next implementation order

1. Recover canonical baseline migrations while continuing schema-independent backend work.
2. Finish document extraction: execute PPTX/JPG/PNG OCR tests, validate language packs, and benchmark large-file capacity.
3. Decouple external integration provider from runtime construction and generic tool contracts using a provider-neutral execution target.
4. Implement personal scope and server-owned assistant profiles/modes.
5. Complete durable multi-step execution and the operation worker scheduling/monitoring design.
6. Validate billing and account deletion SQL against the recovered schema.
7. Integrate the mobile client and run end-to-end flows.
8. Execute full CI, security/RLS regression, disposable database replay, and staging acceptance.
9. Only then create a release candidate and request explicit approval for merge/deployment.

## Explicit non-actions

- main was not changed by this work.
- No canonical Supabase migration was executed.
- No production data, storage, or secrets were changed.
- No external integration provider workflow or worker was activated.
- No billing or account deletion action was run.
- No merge, production deployment, or public release occurred.
- Tests have not been proven to pass for the PPTX addition.

## Phase 130 — Provider-neutral executor result contract

- Added a strict shared `ExecutorResult` contract for accepted/succeeded/failed outcomes.
- Normalized provider results at the dispatcher boundary; retained backward compatibility for external integration provider and existing attribute-style adapter results.
- Typed the provider router against the shared contract and added contract regression tests.
- Report: `docs/architecture/PHASE_130_PROVIDER_NEUTRAL_EXECUTOR_RESULT_CONTRACT_2026-11-29.md`.
- Source read-back verified. Automated test execution remains unproven: the latest GitHub Actions job reported `steps: []` and `runner_id: 0`; do not interpret this as a test pass or source-level test failure.
- Next: run tests/Ruff on a functioning runner, then implement an allowlist-backed local executor. API/MCP adapters and external integration provider-independent registry configuration remain pending.

## Phase 131 — Allowlisted local tool executor

- Added a code-injected, explicit allowlist of async local tool functions; no dynamic imports or shell execution.
- Added strict payload/identity checks, bounded execution timeout, JSON output validation, and no-fallback behavior.
- Ambiguous timeout/exception/invalid-output outcomes remain non-terminal and require reconciliation to avoid unsafe replay after possible side effects.
- Adapter is source-only and not wired into the default runtime; explicit custom registry/executor injection is already supported. No default local catalog or business tools were registered or enabled.
- Unit and dispatcher integration tests added for explicit allowlisting, authorization, output validation, idempotency, timeout, and ambiguous outcomes; tests remain unexecuted because CI runner capacity is unresolved. Handler exceptions are conservatively ambiguous and require reconciliation.
- Report: `docs/architecture/PHASE_131_ALLOWLISTED_LOCAL_TOOL_EXECUTOR_2026-11-29.md`.


## Phase 132 — Ambiguous executor outcome handling

- Changed uncertain executor exceptions and invalid responses to non-terminal `accepted` outcomes rather than terminal failure.
- Added timeout replay regression coverage; clarified that the in-memory idempotency test does not prove durable database replay.
- The transactional operation-outbox handler maps uncertain results to `unknown_outcome`; the worker quarantines that terminal outcome instead of blindly retrying.
- Report: `docs/architecture/PHASE_132_AMBIGUOUS_EXECUTOR_OUTCOME_HANDLING_2026-11-30.md`.
- Tests remain unexecuted; no CI pass is claimed.

## Phase 133 — Provider-neutral registry compatibility

- SupabaseToolRegistry now reads optional `config.execution_provider`, defaulting absent values to `external integration provider`.
- Only external integration provider tools require `workflow_registry`; local/API/MCP definitions retain organization scope, tool roles, and tool risk checks without an external integration provider workflow lookup.
- Added registry tests for local/API/MCP and unsupported providers.
- No SQL or Supabase data was changed.
- Report: `docs/architecture/PHASE_133_PROVIDER_NEUTRAL_REGISTRY_COMPATIBILITY_2026-11-30.md`.

## Phase 134 — Versioned provider target references

- Added `ToolDefinition.execution_target_ref`; non-external integration provider tools require a constrained stable reference.
- Added `execution_target_ref` to existing JSON tool config parsing, with no schema migration.
- Non-external integration provider durable operations use payload contract 1.2; external integration provider continues using contract 1.1 with the old payload shape. Operation handler still accepts legacy 1.0/1.1 payloads.
- Provider target is bound into non-external integration provider fingerprints and compared against the current tenant-scoped registry definition before dispatch.
- Local adapter supports new contract 1.1 and resolves only by explicit target-ref allowlist; legacy contract 1.0 remains supported.
- Added registry, dispatcher, operation-handler and local-adapter regression tests. Tests/Ruff/CI remain unexecuted.
- API and MCP adapters/target catalogs are still not implemented. A configured reference alone does not make these providers executable.
- Report: `docs/architecture/PHASE_134_VERSIONED_PROVIDER_TARGET_REFERENCES_2026-11-30.md`.


## Phase 135 — Allowlisted tenant-scoped API executor

- Added `ApiFunctionExecutor` and immutable `ApiTarget` definitions.
- API target lookup is bound to `(organization_id, execution_target_ref)`; a target configured for one organization cannot be selected by another.
- Requires fixed HTTPS host/port, rejects IP-literal destinations, URL userinfo/query/fragment and path traversal, restricts auth header names, and hides secrets from object representations.
- Resolves DNS before each request and rejects non-public addresses; production egress firewall/network policy remains mandatory to close DNS rebinding between the check and connection.
- Redirects are disabled, request/response sizes and timeouts are bounded, trusted UUID context is validated, and ambiguous remote outcomes remain non-terminal pending reconciliation.
- Added strict server-side `DANG_API_TARGETS_JSON` configuration with per-target organization UUID and secret environment references. No secret values are placed in JSON/database.
- Runtime now routes through `ProviderRoutingExecutor`; the existing external integration provider adapter remains in place and API is added only when configured. Missing providers fail closed rather than falling back to external integration provider.
- Added API executor and runtime tests for tenant isolation, unknown refs, DNS, redirects, response caps, secret references and external integration provider compatibility. Tests/Ruff/live API verification remain unexecuted because Actions reports `steps: null` and its log artifact is unavailable.
- MCP adapter and durable OAuth/secret connection management remain outstanding.
- Report: `docs/architecture/PHASE_135_ALLOWLISTED_TENANT_SCOPED_API_EXECUTOR_2026-11-30.md`.


## Phase 136 — Tenant-scoped allowlisted MCP executor

- Added `apps/api/src/dang/tools/adapters/mcp.py` and optional runtime wiring through `DANG_MCP_TARGETS_JSON`.
- Each target is keyed by organization UUID plus target ref and maps approved DANG tool IDs to exact remote MCP tool names. Model/user input cannot choose a URL, credential, or remote tool name.
- Added Streamable HTTP JSON-RPC initialize/initialized, bounded tools/list pagination, remote input-schema validation, and tools/call. Carries the existing operation idempotency key.
- Added HTTPS/exact-host validation, DNS public-IP checks, redirect/proxy disabling, immutable bindings, managed secret references, session-id validation, timeout and request/response caps, and non-terminal ambiguous call outcomes.
- Added tests for protocol sequence, allowlist, tenant isolation, schema validation, pagination, private DNS, redirect/timeout ambiguity, runtime registration, and provider routing. Tests/Ruff/live MCP interoperability remain unverified; latest integrated Actions run `46312391593` failed with `steps: null` and no retrievable job log, so its root cause is unknown.
- Explicit limitation: SSE responses to Streamable HTTP POSTs are supported, but separate GET-based event streams/progress delivery are not. OAuth, per-user delegated tokens, consent/revocation, other MCP capabilities, and live server verification remain outstanding.
- Cross-provider review found API and local adapters had not accepted durable provider-target contract `1.2`; both now accept the durable shape while retaining legacy support, with dedicated regression tests. Those tests are written but not executed.
- external integration provider is preserved; no migration, database mutation, secret mutation, worker activation, merge, or deployment was performed.
- Report: `docs/architecture/PHASE_136_TENANT_SCOPED_ALLOWLISTED_MCP_EXECUTOR_2026-11-30.md`.


## Phase 137 — external integration provider-optional provider runtime

- external integration provider URL and shared secret are now optional as a pair; partial configuration is rejected. When both are valid, the existing external integration providerAdapter path is preserved.
- API and MCP remain independent optional providers. The Agent Core runtime can start with no external tool provider, allowing base chat/RAG runtime construction without external integration provider.
- The provider router returns a definitive `PROVIDER_NOT_CONFIGURED` failure when the selected adapter is absent and never falls back to another provider.
- The durable operation handler finalizes that specific non-execution condition instead of quarantining it as an ambiguous side effect.
- Added regression tests for no-provider startup, MCP-only startup, partial external integration provider config, no-fallback routing, and durable operation outcome classification. Tests/Ruff remain unverified; latest relevant Actions run `46312682563` failed with `steps: null` and no job log URL.
- Report: `docs/architecture/PHASE_137_external integration provider_OPTIONAL_PROVIDER_RUNTIME_2026-11-30.md`.


## Phase 138 — Explicit local tool runtime registration

- Added optional `local_tools` injection to the default Supabase runtime. Only server-code-provided async callables are accepted by the existing LocalFunctionExecutor allowlist.
- Local tools can now be registered without external integration provider/API/MCP; no dynamic imports or database/model-selected Python function names are used.
- Local tool injection is rejected alongside custom registry/executor injection to avoid silently mixing trust boundaries.
- Added runtime tests for local-only registration and incompatible injection combinations. Latest Actions run `46313072860` failed with `steps: null` and no job log URL; root cause remains unknown, so Tests/Ruff are unverified. Runtime regression coverage now explicitly includes API-only and MCP-only startup without external integration provider.
- Report: `docs/architecture/PHASE_138_LOCAL_TOOL_RUNTIME_REGISTRATION_2026-11-30.md`.


## Phase 139 — Agent Harness lifecycle contract

- Added `apps/api/src/dang/core/harness.py` with explicit run lifecycle states, a closed transition graph, tenant/actor/request-bound snapshots, optimistic versioning, checkpoint revisions, and immutable run policy/counter contracts.
- Checkpoints are finite JSON, deep-copy isolated, and limited to 64 KiB. Stale updates and invalid state transitions fail closed; terminal runs cannot resume.
- Unknown external outcomes require a stable error code and remain terminal, consistent with the existing operation-outbox quarantine behavior.
- Added eight focused regression tests in `tests/test_harness.py`.
- This is the typed lifecycle/checkpoint foundation only: no database persistence, API resume endpoint, loop enforcement, or AgentCore integration is claimed yet. Those are deliberately separated into later phases.
- Tests and Ruff are not yet executed; no CI pass is claimed.
- Report: `docs/architecture/PHASE_139_AGENT_HARNESS_LIFECYCLE_CONTRACT_2026-11-30.md`.


## Phase 140 — Bounded Loop Controller

- Added bounded evaluation of wall time, completed steps, tool calls, model calls, tokens, estimated cost, and consecutive repeated action fingerprints.
- Added immutable trusted-usage counter updates with optimistic version fencing and lifecycle mapping to PAUSED / WAITING_FOR_USER.
- Repeated action fingerprints exclude plan step IDs at the AgentCore boundary so the same tool+arguments pattern is detected across separate plan steps.
- Unit tests cover budget ceilings, repeated patterns, snapshot immutability, trusted metering, and stale-version rejection. CI remains unverified because GitHub Actions jobs expose no steps and no downloadable logs.
- Report: `docs/architecture/PHASE_140_LOOP_CONTROLLER_BUDGET_AND_REPEAT_GUARDS_2026-11-30.md`.

## Phase 141 — AgentCore Harness/Loop enforcement and provider usage metering

- AgentCore now creates a tenant/actor-bound Harness snapshot, transitions through planning/running/completed, checks budgets before every tool dispatch and before final response generation, and returns the snapshot with the run result.
- Budget exhaustion prevents the next dispatch; repeated consecutive tool+argument fingerprints stop before the third repeated dispatch and request user review.
- Tool approvals use the existing approval gate; failures/rejections are represented as terminal Harness states.
- ModelRouter captures provider usage metadata request-locally for Gemini, Ollama and OpenAI-compatible providers without storing prompts or generated content.
- Provider pricing can be configured explicitly in micro-USD per 1,000 input/output tokens. Harness budget and fail-closed usage policies are configurable via server environment settings; no prices or credentials are hardcoded.
- Missing token usage and missing pricing are tracked separately; policies can pause execution when either is required but unavailable.
- Tests added for AgentCore enforcement, model usage aggregation/router capture, pricing configuration, and policy parsing. CI remains unverified (job steps empty, log artifact unavailable).
- Report: `docs/architecture/PHASE_141_AGENTCORE_HARNESS_LOOP_ENFORCEMENT_2026-11-30.md`.

## Phase 142 — Harness user decision/resume contract

- Added authenticated-decision contract for continue, stop, and replan; tenant scope and optimistic version are mandatory.
- Initiating actor can decide on own run; owner/admin/manager can act within tenant. Authorization values must come from verified server-side identity and active membership.
- Harness cannot bypass WAITING_FOR_APPROVAL; tool approval remains on the existing persisted approval path.
- Added tests for continue/replan/stop, cross-tenant denial, unauthorized actor, stale version, and approval-gate separation.
- This remains an in-memory contract. No public resume endpoint or durable run repository is claimed.
- Report: `docs/architecture/PHASE_142_HARNESS_USER_DECISION_AND_RESUME_CONTRACT_2026-11-30.md`.

## Remaining Harness/Loop release blockers

- Durable run creation and Harness snapshot persistence are not implemented. Existing `agent_run_steps` snapshots and run leases are not sufficient to persist the full Harness policy, counters, state, pending user decision, and continuation cursor without a verified run-level schema/RPC contract.
- Canonical historical migrations defining the base `agent_runs` schema are missing from the source branch. Do not invent a replacement schema or apply migrations until the exact canonical sources are recovered.
- No restart-safe multi-step continuation, authenticated resume API, or autonomous run worker is connected.
- Wall-clock timing now starts at AgentCore request entry, before tool discovery and RAG retrieval. Time spent in registry/RAG/planning is enforced at the next safe scheduling boundary; in-flight calls cannot be preempted.
- Provider usage metadata is captured for successful responses; failed provider attempts and exact pricing for each deployed model/version still need operational configuration and validation.
- Harness/Loop test suites have not been proven passing. CI job records currently return empty steps and missing log artifacts.


## Phase 143 — Durable Harness checkpoint store

- Added `SupabaseHarnessCheckpointStore` using the existing tenant-scoped run-step RPCs; it appends versioned Harness snapshots to `agent_run_steps` under the caller's active lease token.
- Snapshot writes are capped below the existing 64 KiB database limit, reject common secret-bearing keys, reject stale snapshot versions, and use strict tenant/run validation on restore.
- Latest checkpoint corruption, unsupported schema, uncommitted checkpoint, or failed write stops recovery; the store does not silently fall back to older state.
- Added tests for round-trip, append ordering, lease requirement, missing run, write rejection, secret/size limits, corruption, and tenant mismatch.
- RecoveryWorker can optionally restore the latest checkpoint while holding its run lease and pass it to a Harness-aware handler. It defers rather than executing when a checkpoint exists but the handler cannot consume it, and blocks on corrupt checkpoint state. The foreground AgentCore path and a production Harness-aware resume handler remain unwired.
- Added a bounded, versioned Agent resume envelope that reconstructs plans only against the current tenant/role-authorized tool catalog, checks tool versions and schemas, validates dependencies/bindings, binds results to tenant/actor/request IDs, enforces ordered successful-step prefixes, and refuses to bypass approval-gated steps. This is not yet embedded by AgentCore or consumed by a production recovery handler. Dedicated tests are written but CI remains unverified because Actions exposes no step list or retrievable logs.
- Run creation and full restart-safe orchestration remain blocked by missing exact canonical baseline SQL sources and an unverified run-creation call path.
- Report: `docs/architecture/PHASE_143_DURABLE_HARNESS_CHECKPOINT_STORE_2026-11-30.md`.


- Phase 143 follow-up: RecoveryWorker now blocks on any checkpoint-store exception and propagates cancellation while releasing the lease. Regression tests cover timeout and cancellation behavior but are not CI-verified.
- Confirmed foreground API currently creates no `agent_runs` row and claims no run lease; AgentCore's in-memory run ID is the request ID, while checkpoint RPCs require a real existing run row plus active lease. Do not wire writes until the canonical run-creation schema/RPC and missing baseline migrations are recovered.


- Phase 143 follow-up (2026-11-30): strict parity checks were added to the persisted Agent plan restore path. Restore now rejects malformed plan fields, invalid step IDs, duplicate/self/forward dependencies, invalid step text, malformed bindings, and invalid respond-step tool references; it rechecks the current authorized tool version/risk/schema/approval contract. Negative regression tests were added. Source read-back was verified; automated execution remains unverified. This does not resolve the missing canonical run creation schema or wire foreground AgentCore checkpoint persistence.

- Phase 143 CI update: Actions run 46374253798 failed on the latest source commit; the test job had no step list/log artifact, and retry attempt 2 failed the same way with no retrievable logs. No pass is claimed; root cause remains undetermined.

- Phase 143 follow-up (2026-11-30): Checkpoint encoder now validates successful outputs against the planned tool's output schema before persisting, matching restore-time validation. Added a negative regression test and corrected a pre-existing restore-scope test that was failing inside the encoder instead of exercising restore. CI retry still fails with no job steps/logs; tests remain unverified. Run creation and lease acquisition remain blocked pending canonical baseline SQL.

- Phase 143 follow-up (2026-11-30): Encoder now rejects disabled/cross-tenant tools and validates successful output against the planned tool output schema before checkpoint serialization. Regression tests cover both conditions. Corrected the restore request-scope test so it reaches restore validation rather than failing during encoding. CI still fails rapidly with empty job steps and no retrievable logs/annotations; test outcome remains unverified.


- Phase 141 follow-up (2026-11-30): AgentCore now transitions Harness snapshots to terminal FAILED/REJECTED states on dependency-not-met, missing-tool-definition, and argument-binding early exits, aligning lifecycle state with the returned run status. Regression tests were added and read back. Automated execution remains unverified; Phase 143 durable integration is still blocked by the missing canonical run-creation contract and must not be claimed complete.


- Phase 143 follow-up (2026-11-30): Strict exact-integer validation now rejects boolean step indexes in both Supabase run-step persistence and Harness checkpoint state validation. Regression tests cover read and write boundaries. Source/test read-back only; automated execution remains unverified.


- Operation worker follow-up (2026-11-30): Accepted external tool executions now retain the provider workflow execution ID in the operation result while remaining quarantined as unknown_outcome; no blind retry is introduced. Automated provider polling/reconciliation is still missing. Optional worker composition and an authenticated internal batch endpoint exist, but no production worker/scheduler was activated. Regression test added; CI execution unverified.

- Phase 143 run-creation re-audit (2026-11-30): confirmed TrustedExecutionContext.request_id is UUID-shaped but AgentCore only reuses it as an in-memory Harness run ID; foreground API has no agent_runs insert or run-lease acquisition. Tracked execution migrations require an existing agent_runs row and do not create the base table. Seven canonical baseline SQL source bodies remain missing, so do not infer insert schema or wire checkpoint writes until authoritative SQL is recovered.
- external integration provider observer identity hardening (2026-11-30): returned execution ID must be an exact string match; coercible non-string IDs are rejected. Added regression test and documentation. Source write/read-back still needs final verification; CI remains unverified.

- Canonical migration recovery search (2026-11-30): checked main and all ten listed repository branches, then queried commit history for each of the seven exact missing baseline migration paths. No authoritative SQL file or historical commit was found in the repository. Recovery requires an external authoritative backup/source; do not synthesize SQL from the live schema.


## Canonical Supabase read-only verification — 2026-11-30

The manifest identifies canonical project `xxcofgrqofonjqrckkze`; this exact reference was verified against the Supabase project metadata (name DANG, region eu-central-1, status ACTIVE_HEALTHY). Read-only live inspection confirmed the seven baseline migration versions listed in this report and the public `agent_runs` table. It did **not** find public `agent_run_steps` or `agent_run_leases` relations, nor public RPC functions matching `agent_run%`, `run_lease%`, or `run_step%`. The live `agent_runs.status` check currently allows queued/running/succeeded/blocked/failed/cancelled; it does not show the later feature status `awaiting_approval`.

This means the Phase 143 checkpoint adapter's required run-step and lease-fencing database contracts are not present in the canonical database at this inspection time. The later feature migrations that define those contracts remain unapplied according to the live migration ledger. The existing `agent_runs` table alone is insufficient to save or restore checkpoints. No DDL, data write, migration, or function execution was performed; only project metadata, migration inventory, table catalog, and PostgreSQL catalog SELECTs were read.


## Follow-up runtime and schema contract audit — 2026-11-30

Additional read-only inspection of canonical project `xxcofgrqofonjqrckkze` and current branch source found:

1. The live `public.agent_runs` table has primary key `(id)`, and unique key `(organization_id, request_id)`; it does **not** have a unique constraint on `(organization_id, id)`. The source migration `20261126240000_dang_atomic_run_leases.sql` declares `agent_run_leases_run_fk` referencing `agent_runs(organization_id, id)`. PostgreSQL requires a matching unique/primary key on the referenced column set. The migration therefore cannot be assumed applicable to the live schema as-is; this prerequisite must be resolved from canonical schema history and a disposable database replay before any deployment.
2. The live `agent_runs.status` CHECK currently permits only `queued`, `running`, `succeeded`, `blocked`, `failed`, and `cancelled`. It does not include the feature-level `awaiting_approval` value. The lease migration only claims queued/running runs, but any later transition/status contract must be reconciled with this live CHECK.
3. Current `AgentCore.handle` initializes Harness `run_id=context.request_id`. It does not create or load a corresponding `agent_runs` row, and does not invoke `SupabaseHarnessCheckpointStore.save`. The checkpoint adapter explicitly requires a pre-existing run row and active lease. Thus the current request ID is not yet a proven durable run identity, and AgentCore cannot persist its Harness state through the adapter.
4. `RecoveryWorker` can optionally load a checkpoint under a lease, but only delegates to a handler implementing `handle_with_harness`. The current `SupabaseRecoveryActionHandler` implements only `handle`, and its scope is verification of an already-running external execution; it does not reconstruct the saved `ExecutionPlan` or resume remaining AgentCore steps. No production Harness-aware recovery handler is configured by `runtime_factory.py`.
5. The existing `AgentResumeEnvelope` encoder/restore contract is a standalone module; current AgentCore and runtime factory do not call it. Full plan reconstruction and remaining-step execution therefore remain unintegrated.

These are source/runtime blockers, not just missing tests. No SQL, DDL, database rows, migrations, secrets, worker activation, or deployments were changed during this audit. Evidence came from PostgreSQL catalog SELECTs and read-only GitHub source inspection. Phase 143 remains blocked.


### Clarification — ordered migration prerequisite

The feature migration `20261126180000_dang_tool_execution_persistence.sql` adds the required `UNIQUE (organization_id, id)` constraint to `agent_runs` before creating `agent_run_steps`; this is the intended prerequisite for later composite foreign keys. The live database currently lacks that constraint because the feature migration set is not applied. This is not proof that the ordered chain itself is invalid. A complete disposable replay from the exact seven baseline migrations remains mandatory. The live `agent_runs.status` CHECK does not include `awaiting_approval`; the full migration sequence must be checked for a deliberate status constraint update before relying on such a run-level state. No database changes were made.


## CI migration-coverage correction — 2026-11-30

A workflow audit found that `.github/workflows/python-quality.yml` applied `20261126230000_dang_run_step_recovery.sql` and then the run-lease migration, but omitted `20261126233000_dang_run_step_workflow_reference.sql`. That omitted migration adds `execution_target_ref` and replaces the run-step RPC signature used by the current recovery/checkpoint adapter. The Python Quality workflow now applies this migration in timestamp order between the run-step recovery and atomic run-lease migrations. The workflow file was read back after the branch write.

The resulting commit's Python Quality run still completed as failure in approximately three seconds; GitHub returned `steps: null` and `logs_url: null`. A retry of the previous failed job also completed as failure without logs. Therefore this workflow edit is source-verified but its SQL replay and Python tests remain unverified. No production migration or database change was performed.
