# Phase 134 — Versioned Provider Target References

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Bind non-external integration provider tools to a stable, server-resolved target reference and preserve old external integration provider execution contracts.

## Implemented source changes

### Typed contract

- Added optional `ToolDefinition.execution_target_ref`.
- Non-external integration provider providers (`local`, `api`, `mcp`) require a reference.
- Reference syntax is restricted to 1–128 characters using an explicit identifier pattern.
- external integration provider tools continue to require `execution_target_ref` and reject an execution target reference.

### Supabase tool registry

- Reads `execution_target_ref` from the existing tenant-scoped `tool_registry.config` JSON object.
- Rejects non-external integration provider definitions without a valid reference.
- Continues to resolve external integration provider through the existing tenant-scoped `workflow_registry` lookup.
- No database column, migration, RPC, RLS policy, or Supabase data change was made.

### Durable execution contract

- Non-external integration provider durable operations use contract `1.2` and include `execution_target_ref`.
- external integration provider durable operations retain contract `1.1` and the prior tool-object shape.
- The operation handler accepts `1.0`, `1.1`, and `1.2`; legacy payloads remain readable.
- For contract `1.2`, the worker compares the accepted provider and target reference against the current tenant-scoped registry definition before dispatch. Target drift fails closed.
- The provider and target reference are included in non-external integration provider idempotency and approval fingerprints. external integration provider fingerprint shape is preserved.
- Synchronous non-external integration provider executor payloads use contract `1.1`; external integration provider remains on contract `1.0` and does not receive the new target-reference field.

### Local adapter

- Retains support for legacy local contract `1.0`, keyed by the registered tool ID.
- Supports contract `1.1` and resolves only by the explicit target reference in the server-side callable allowlist.
- Does not fall back from an unregistered target reference to the tool ID.

## Added/updated tests

- Registry tests cover all three non-external integration provider providers with target references and reject a missing reference.
- Dispatcher tests assert target references and the versioned non-external integration provider executor envelope.
- Operation-handler tests cover matching target references and reject target drift after durable acceptance.
- Local adapter tests cover target-reference allowlisting and prohibit fallback to tool ID.
- Existing legacy external integration provider and local contract fixtures remain present.

## Safety boundaries and remaining work

- API and MCP adapters are not implemented or configured by this phase. A reference in a tool definition does not make an API/MCP destination executable.
- Future API/MCP adapters must resolve references only through trusted server-side catalogs/secrets, enforce tenant and user scopes, and never accept model-supplied URLs, credentials, or arbitrary headers.
- The local callable map is the execution allowlist; a tenant-controlled reference not present in that map cannot execute.
- No existing external integration provider workflow was modified, activated, published, disabled, or deleted.
- No secrets, production settings, workers, schedulers, billing, Supabase data, or migrations were changed.

## Validation status

- Source files and tests were read back from the target branch after sequential writes.
- Tests, Ruff, and CI have not been run for this phase. No test-pass claim is made.
- `main` remains unchanged at `955e6f916d097c248818126c214b44b21b16d5a9`.
- PR #4 remains open and unmerged.

## Next gates

1. Run targeted tests for contracts, registry, dispatcher, operation handler, and local executor; then Ruff and full CI.
2. Implement a server-side API target catalog and HTTP adapter with HTTPS-only destinations, strict host allowlists, DNS/IP SSRF protections, no redirects by default, bounded body/timeouts, and secret references.
3. Implement an MCP connection catalog and adapter with explicit server/tool allowlists, OAuth/secret references, tenant/user scoping, approval, audit, and metering.
4. Wire provider adapters through runtime construction without making external integration provider configuration mandatory for non-external integration provider-only deployments.
5. Recover canonical SQL migration sources before any schema-dependent changes or production rollout.
