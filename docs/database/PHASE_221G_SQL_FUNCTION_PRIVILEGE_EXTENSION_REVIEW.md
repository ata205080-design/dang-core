# Phase 221-G — SQL Function Privilege and Extension Deployment Contract Review

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: `3f3fd291e0935908a011bd092854f60287705fdd`

## Scope

Performed a source-level pass over all **53 timestamped SQL migrations** currently present in `supabase/migrations/`, focusing on:
- function declarations and replacement signatures,
- `SECURITY DEFINER` usage,
- fixed `search_path`,
- explicit `REVOKE` and `GRANT EXECUTE`,
- explicit function ownership statements,
- extension and Supabase project configuration artifacts.

This was a static repository review only. No database catalogs were queried and no SQL was executed.

## Positive findings

1. The high-risk worker RPC families (durable run leases, idempotency, recovery discovery, transactional outbox, account deletion worker lifecycle, and RTDN service lookup) are generally implemented as `SECURITY DEFINER` with a fixed `search_path`.
2. Service-side worker functions commonly revoke execution from `PUBLIC`, `anon`, and `authenticated`, then grant only to `service_role`.
3. User-facing RPCs in knowledge, conversation, approval and subscription flows explicitly revoke broad execution and grant to `authenticated`, with identity and tenant checks in the function body.
4. The later billing usage migration narrows `record_billing_usage` to the trusted service role; the Python adapter reviewed earlier uses the trusted server path.
5. The RTDN binding lookup added in Phase 221-E follows the same service-only pattern.
6. `private.can_manage_org_billing` is revoked from all application roles, including `service_role`; its use is intended from owner-executed privileged functions rather than direct application calls.

## Open privilege and ownership questions

### 1. No explicit function owner declarations

No `ALTER FUNCTION ... OWNER TO ...` or function-level `OWNER TO` declarations were found in the 53 migration files.

For `SECURITY DEFINER` functions, the effective owner therefore depends on the role that applies the migration. That role becomes a critical trust boundary because it determines the function's privileges and potential RLS bypass behavior.

Required closure:
- Establish the exact migration execution role in the supported Supabase deployment path.
- Define the intended owner for each SECURITY DEFINER function family.
- Verify owners through `pg_proc.proowner` and `pg_roles` in the disposable PG17 harness.
- Verify owner role membership, BYPASSRLS, schema CREATE, table privileges, and whether the function owner can be assumed by application roles.
- Add explicit ownership normalization only after confirming the supported platform role and ensuring the change is portable to Supabase.

Do not blindly hardcode an owner before the target platform contract is established.

### 2. Default EXECUTE privilege and effective-role verification

The migrations contain explicit revokes/grants for most externally callable privileged functions, but a source scan cannot establish effective privileges after all historical replacements, role membership, default privileges and platform-level grants are combined.

Required closure:
- Query `has_function_privilege` for `PUBLIC`, `anon`, `authenticated`, `service_role`, and the actual function owner.
- Check every overload by exact identity arguments, not just function name.
- Include helper and trigger functions, not only PostgREST-facing RPCs.
- Confirm that `SECURITY INVOKER` functions do not accidentally depend on inaccessible helper objects.
- Confirm schema USAGE and function EXECUTE are both constrained as intended.

### 3. Extension deployment contract remains unpinned

The branch tree does not contain `supabase/config.toml` or another explicit extension-version deployment manifest. The reconstructed reference snapshot uses vector and digest/crypto functionality, but it is not authoritative for installed versions or extension schemas.

Required closure:
- Identify the actual extension set required by the 53 migration chain and application queries.
- Pin or explicitly document supported extension versions and schemas for the PG17 harness and Supabase target.
- Confirm the vector operator class, vector dimensions and schema qualification used by knowledge retrieval.
- Confirm digest/crypto functions resolve from the intended schema.
- Ensure extension installation is provisioned by the supported platform process, not assumed from the reconstructed snapshot.

## Important non-findings

- No claim is made that every SECURITY DEFINER function is exploitable or misconfigured.
- Absence of an explicit owner clause is not proof of an incorrect live owner; it is an unresolved deployment contract.
- Presence of a fixed search_path and a REVOKE/GRANT pair is not proof of correct effective permissions.
- No production Supabase state was inspected.

## Gate

**Phase 221-G: static privilege, function-owner and extension deployment review recorded for all 53 current SQL migrations.**

Phase 221 remains open. Effective catalog verification, function-owner policy, extension pinning, complete Python/RPC reconciliation and PostgreSQL 17 replay are still required.

No database was contacted, no SQL was executed, no migration was applied, and no deployment, merge or worker activation occurred.
