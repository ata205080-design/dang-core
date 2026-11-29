# Phase 39 — Tool Permission Derivation and Capability Isolation Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the active Agent Run route, Supabase identity provider, TrustedExecutionContext, AgentCore permission derivation, GuardrailEngine and ToolDispatcher policy authorization.

No source code, SQL, database, n8n, Cloudflare, secret, CI or production configuration was changed. No tests were executed.

## 1. Authentication and tenant identity are server-derived
The active route verifies the Supabase access token and resolves one active organization membership. It constructs TrustedExecutionContext using the authenticated organization ID, user ID and membership role. The client cannot submit a role or user ID in AgentRunBody.

This identity boundary should be preserved.

## 2. Effective tool permissions are currently derived from role allowlists
The route initializes `permissions=set()`. AgentCore then adds `tool:<tool_id>:execute` for every enabled tenant tool returned by the registry whose `allowed_roles` includes the current role.

GuardrailEngine and ToolDispatcher both call `authorize_tool`, which checks:
- tool enabled;
- tenant ownership;
- actor role included in tool.allowed_roles;
- permission string present in TrustedExecutionContext.

Because AgentCore generates the permission string from that same role allowlist immediately before planning, the permission check is not an independent grant. In the current runtime, effective authorization is therefore role-based tool allowlisting, not a separately administered per-user/per-application capability grant.

This is not a client-controlled privilege escalation: the registry and role are server-trusted. It is a capability-model limitation if DANG intends finer permissions than organization roles.

## 3. Implication for the product's independent usage modes
The product decision defines three independently selectable modes:
- personal assistant;
- customer-response assistant;
- combined personal + customer-response assistant.

Those modes must become actual capability boundaries, not merely UI toggles. The current TrustedExecutionContext has no application-mode, personal-vs-organization scope, channel scope, or per-user capability grants. The current tool permission derivation cannot by itself enforce separation between personal memory/actions and organization/customer data.

The combined mode must be an explicit union of separately authorized capabilities, not a shared memory namespace or a blanket role expansion.

## 4. Required additive capability contract
Before exposing these modes in the mobile client, define a server-owned capability resolver that derives effective capabilities from:
- verified user identity;
- active organization membership and role;
- selected enabled product mode;
- explicit organization-admin grants;
- user-owned personal scope;
- tool/connector operation scope;
- data classification and channel restrictions.

The resolved capability context should be immutable for a run, persisted with the durable run envelope, and revalidated before each side effect. Personal scope and organization scope need distinct resource ownership and RLS predicates. A personal capability must never authorize access to organization memory, and an organization role must never authorize personal data access without an explicit personal grant.

## 5. Preserve existing role and guardrail controls
Do not remove `authorize_tool`, GuardrailEngine, registry role intersections, Supabase membership checks or RLS. Capability grants should narrow the existing role-based allowlist, never widen it. The Planner must not author permissions or capability claims.

## 6. Tests required
- viewer cannot execute an operation not granted to viewer;
- role-allowed tool without explicit capability grant is denied when granular mode is enabled;
- personal-only mode cannot read or write organization memory;
- customer-response-only mode cannot access personal memory;
- combined mode uses two isolated scope handles and does not merge their storage namespaces;
- capability revocation during a long-running run is rechecked before the next side effect;
- tenant/user spoofing and cross-organization resource references fail closed;
- stored run envelope records the exact capability version and selected mode.

## Outcome
Current source provides sound Supabase identity and tenant membership derivation, but tool authorization is effectively role allowlist-based. Independent personal/customer/combined modes and granular capability grants are not yet represented in the execution context. This should be implemented as a narrowing authorization layer after durable Agent Run identity exists, not by changing or weakening current role/RLS controls.
