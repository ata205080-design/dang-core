# Phase 227 — Firebase-to-Postgres Trust Boundary Decision

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Design basis: Phases 224–226 and the current Firebase chat first-slice implementation.

## Decision status

**Architecture decision proposed and recorded: use a server-mediated Firebase identity boundary.**

This is a design decision for the next implementation slice, not an assertion that the production resolver or schema conversion is already implemented. It must be reviewed against the clean-install baseline before any SQL is generated.

## 1. Selected request path

```text
Mobile / Web client
  | Firebase ID token (Bearer)
  v
DANG API
  | 1. Verify signature, issuer, audience, expiry and Firebase project
  | 2. Check revocation according to configured Firebase verifier policy
  | 3. Extract canonical Firebase UID (bounded TEXT, <=128)
  v
Membership Resolver (server-only)
  | Query active membership using server-held Supabase credential
  | Derive organization_id and role from database; never from request body
  v
Authorization / Permission Engine
  | Check role + resource/action policy
  v
Narrow Supabase RPC gateway (server-only service credential)
  | Every tenant RPC revalidates active membership and actor binding
  | UUID resource IDs remain UUID; user identity is Firebase UID TEXT
  v
PostgreSQL
```

The Firebase ID token is not sent to PostgREST as if it were a Supabase access token. The API does not mint a custom Supabase JWT in this phase. The Supabase service credential is never shipped to a client, model, tool definition, prompt, or log.

## 2. Identity contract

- Canonical application user key: Firebase UID, TEXT, non-empty, trimmed, maximum 128 characters.
- Organization, conversation, message, request, approval, operation, run, document, lease and idempotency resource identifiers retain their independently defined UUID types.
- Organization and role are derived from the active database membership row.
- The API request body may contain business input only. It cannot select or override UID, organization, role, permission, actor or owner.
- Actor identity for an RPC is populated exclusively from the verified server-side principal.
- Do not cast Firebase UID to UUID and do not silently map it to `auth.users.id`.

## 3. Database access boundary

1. Only the DANG backend may hold the Supabase service credential.
2. Client-facing requests must not use a generic PostgREST table proxy.
3. Tenant-scoped application data access must go through narrow, versioned RPC contracts or an equally constrained server repository method.
4. Each tenant RPC must validate the supplied Firebase UID and organization against the current active membership relation inside the same database transaction as the protected read/write.
5. Mutating RPCs must additionally validate role/permission, resource ownership, expected version/fencing token, and idempotency as applicable.
6. RPC execution grants are limited to the server role. Revoke unintended execution from `anon` and `authenticated`; pin SECURITY DEFINER `search_path`; schema-qualify referenced objects; avoid dynamic SQL.
7. Do not rely on RLS to identify an end user when a service-role credential is executing: service-role access bypasses ordinary RLS policy evaluation. RLS and table grants remain defense-in-depth for non-service roles, not a substitute for the RPC membership checks.
8. The service credential must be restricted to the minimum feasible schema/function/table grants. No client-controlled RPC arguments may be treated as trusted merely because the caller is service_role.

## 4. Membership lifecycle

- Membership lookup is database-backed; environment JSON is removed only after the new schema, resolver, and tests are merged through review.
- No positive membership cache in the first production slice. Every request resolves current membership; every tenant RPC rechecks it.
- Inactive, deleted, suspended or absent membership denies access.
- Role changes are read from the database on the next request and rechecked inside protected RPCs.
- Multi-organization users must select an organization only from memberships returned by the server; selection is revalidated before use.
- Firebase token revocation and membership revocation are separate controls: both must be enforced.
- Resolver/database outage fails closed; no fallback to environment membership or stale role.

## 5. RLS and direct database access policy

This design intentionally avoids pretending a Firebase token is a Postgres user JWT.

- `anon` and `authenticated` receive no direct access to sensitive application tables or privileged tenant RPCs unless a later, separately reviewed client access design explicitly grants it.
- Backend-only service-role execution is the trust boundary for this API path.
- Since service_role bypasses RLS, each RPC must implement tenant and actor checks explicitly. RLS catalog tests alone cannot prove this contract.
- SQL tests must call RPCs as the actual permitted database role and assert that missing membership, wrong tenant, wrong actor and insufficient role are denied.
- Tests must separately assert that anon/authenticated cannot invoke privileged RPCs or read protected tables.
- A future per-user PostgREST/RLS design may be considered only if DANG adopts a supported Supabase custom-JWT signing flow with key rotation, audience/issuer validation, expiry, revocation strategy and end-to-end RLS tests. It is not part of this phase.

## 6. Required implementation order

1. Approve this trust-boundary decision and the canonical Firebase UID TEXT contract.
2. Complete the authoritative clean-install schema source, including grants, default privileges, RLS, RPCs and indexes.
3. Create a typed membership relation keyed by Firebase UID TEXT and organization UUID, with constrained roles and explicit active/revoked lifecycle.
4. Implement a database-backed resolver using a server-only Supabase credential; remove client/environment influence over tenant and role.
5. Implement shared authorization dependencies and narrow RPC/repository boundaries; ensure all user/actor columns and RPC parameters use TEXT consistently.
6. Convert only user identity columns and actor parameters; preserve UUID resource IDs.
7. Add transaction-level membership checks to every tenant RPC, including reads, writes, worker resume, approval, billing and account-deletion paths.
8. Add revocation, role-change, cross-tenant, actor-spoof, privilege, concurrency and outage tests.
9. Run a fresh PostgreSQL 17 clean-install replay and full ordered feature migration replay.
10. Enable the resolver only after CI passes; keep the old allow-list disabled outside explicitly marked local tests.

## 7. Mandatory negative test matrix

| Scenario | Expected result |
|---|---|
| Invalid/expired Firebase token | 401; no database business operation |
| Revoked Firebase token | 401; no business operation |
| Valid UID, no membership | 403 |
| Membership inactive/deleted | 403 |
| Client supplies another UID | Ignored/rejected; verified token UID remains actor |
| Client supplies another organization | Rejected unless active membership exists and selection is server-validated |
| Client supplies elevated role | Ignored; role comes from database |
| Role downgraded during session | Next request and protected RPC deny newly forbidden action |
| Cross-tenant resource UUID | No data disclosure; deny/not-found according to API contract |
| Stale durable-run actor or fencing token | RPC rejects |
| Service credential unavailable | Fail closed; 503 |
| anon/authenticated calls privileged RPC | Permission denied |
| Service-role RPC with forged actor not in membership | Permission denied |

## 8. Explicit non-goals

- No custom Firebase-to-Supabase JWT minting.
- No automatic Firebase UID to UUID conversion or identity-link table.
- No global UUID-to-TEXT replacement.
- No direct client access to the service credential.
- No live database migration, reset, deployment, merge or production resolver activation in this phase.

## Gate

**Phase 227 design: PASS — a concrete server-mediated trust boundary and negative-test contract are defined.**

**Implementation gate: BLOCKED — canonical schema/baseline, coordinated TEXT identity migration, DB-backed resolver, RPC membership checks and PostgreSQL 17 replay remain outstanding.**

The next implementation phase should build the membership schema and resolver only after the clean-install baseline contract is approved. No production database was accessed or changed.
