# Phase 16 — Universal API/MCP Integration Readiness and Existing Schema Reconciliation
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## 1. Architecture decision
DANG integrations are open-ended. API and MCP are first-class protocols; Slack, Telegram, Instagram and any future service are connector packages/templates, not a closed list. All connector operations must enter the existing trusted Agent Core → ToolDispatcher → Guardrail/approval → durable execution boundary. n8n remains an optional orchestrator, not the integration control plane or security authority.

The normative design is documented in `docs/architecture/UNIVERSAL_API_MCP_INTEGRATION_ARCHITECTURE.md`.

## 2. Live schema inventory (read-only)
Canonical DANG Supabase project: `xxcofgrqofonjqrckkze`.

The live public schema currently contains these 14 tables:
`agent_runs`, `agents`, `audit_events`, `conversations`, `departments`, `knowledge_chunks`, `knowledge_documents`, `messages`, `organization_members`, `organizations`, `profiles`, `tool_registry`, `user_settings`, `workflow_registry`.

There are no dedicated connector catalog, organization connection, connection-grant, API-key, MCP-server, webhook-subscription or connector-usage tables in the current public schema inventory. Important existing fields do exist: `tool_registry.secret_ref` and `workflow_registry.credential_ref` are nullable text references. Preserve and investigate these fields before designing any new vault-reference table; do not assume they contain secrets or that their referenced secret manager is configured.

Existing `tool_registry` and `workflow_registry` are already tenant-scoped and should remain the authoritative source for currently supported tool/workflow definitions. They do not alone represent the full lifecycle of external connection instances, OAuth/API-key rotation, granted scopes, inbound webhook subscriptions or MCP server trust/pinning.

## 3. Existing backend surface
- FastAPI registers approval, billing, privacy and knowledge routers and exposes `POST /v1/agent/run`.
- Agent Core uses a Supabase-backed tool/workflow registry and a single governed ToolDispatcher.
- The only executor adapter currently registered in Agent Core is n8n.
- No generic outbound API connector runtime, inbound connector webhook router, MCP client/server registry or connection lifecycle API was found in the inspected `apps/api/src/dang` tree.
- Billing/usage/ledger modules and migration source files exist in the repository, but the live canonical Supabase migration ledger currently contains only seven migrations through `dang_rls_policy_performance_and_fk_indexes`; the billing migrations are not recorded as applied. The live schema inventory also contains no public billing/usage/ledger tables. Therefore billing code is not proof of a live financial database foundation. Do not create a parallel ledger, but do not assume connector metering is production-backed until billing migrations and provider configuration are separately approved and verified.
- The existing `audit_events` and execution persistence need a field/retention/access review before deciding whether connector lifecycle audit can reuse them or needs a narrowly scoped extension.

## 4. Important implementation consequence
Do not add provider-specific Slack/Telegram/Instagram logic directly to Agent Core and do not let an MCP client bypass ToolDispatcher. The generic API adapter and MCP adapter must both implement the existing ToolExecutor boundary or a small protocol-compatible extension of it. The tool manifest remains the policy object; connection instance and credentials are separate tenant-bound objects.

A connector connection must not be considered active merely because a provider endpoint or MCP server responds. It becomes usable only after:
- server-side connection ownership and tenant binding;
- authentication/secret reference validation;
- explicit scope/grant approval;
- admin selection of individual operations;
- schema and risk classification;
- successful health/identity check;
- policy and quota assignment.

## 5. Schema work is not yet authorized or designed to migration-level detail
The proposed logical entities are a design inventory only. Before writing migrations, inspect current `agents`, `audit_events`, `tool_registry`, `workflow_registry`, organization settings and billing contracts to decide whether existing entities can be extended safely. Also select the approved secret manager/vault; never store raw provider credentials in ordinary Supabase rows.

No migration, table, column, RLS policy, trigger, function, or live row was created or changed in this phase.

## 6. Ordered delivery plan
A. Complete current Agent Core/n8n test and positive trust-contract gates.
B. Define versioned, closed JSON connector manifest contracts and validation tests (API and MCP protocol kinds; no vendor hardcoding).
C. Implement generic outbound API executor with HTTPS destination allowlisting, SSRF/DNS/IP protections, redirects disabled, bounded response/timeouts and secret redaction.
D. Add tenant connection/grant/secret-reference lifecycle only after vault choice and schema reconciliation.
E. Add signed inbound webhook intake at Cloudflare edge with replay/idempotency and tenant resolution.
F. Add MCP client/registry with server identity pinning, admin-selected tools, untrusted discovery metadata and the same ToolDispatcher controls.
G. Reuse billing metering and append-only ledger for usage/cost.
H. Add mobile-only connection setup, tool selection, revocation and activity UX.
I. Add vendor templates (Slack, Telegram, Instagram and others) as packages/configuration, not as the platform's hardcoded capability ceiling.

## 7. Gate
| Requirement | Evidence | Status |
|---|---|---|
| Open-ended API + MCP architecture | Architecture decision recorded | Defined |
| Existing tool/workflow registry | Live schema and source inspection | Present; keep |
| Generic API executor | No adapter found in inspected source | Not implemented |
| MCP client and server registry | No module found in inspected source | Not implemented |
| Tenant connection lifecycle | No dedicated schema/API found | Not implemented |
| Secret manager selection | Not confirmed | Open decision |
| Connector usage metering | Existing billing base; connector attribution not implemented | Partial |
| Inbound signed webhooks | Cloudflare Gateway exists for DANG ingress; generic provider webhooks not found | Partial |
| Migrations or production mutations | None | Not performed |

## Outcome
Universal API/MCP extensibility is now a first-class architecture requirement. The live schema confirms that connector lifecycle management is a genuine missing layer; it must be added without replacing the existing registry, Agent Core, RAG, security, n8n, billing or ledger foundations. The next safe coding increment is the connector manifest/validation contract, followed by a generic API executor, after the current execution test gate is observable.


## 8. Additional live-schema correction (verified after initial draft)
A separate read-only query of `information_schema.columns` confirmed:
- `tool_registry.secret_ref` exists;
- `workflow_registry.credential_ref` exists.

These are existing nullable text reference fields and should be reused/understood before adding any secret-reference storage. They do not prove a configured vault, encryption, rotation or access-control lifecycle.

A separate read-only query of `supabase_migrations.schema_migrations` confirmed exactly seven applied DANG migrations, ending at `20261126151030 dang_rls_policy_performance_and_fk_indexes`. The repository's billing migration source files are not in this live ledger. The live schema inventory has no public billing/usage/ledger tables. Correct status: billing application code and migration source are present, but live financial persistence is not verified/applied in the canonical database. Do not use it as an assumed production-ready connector metering store.
