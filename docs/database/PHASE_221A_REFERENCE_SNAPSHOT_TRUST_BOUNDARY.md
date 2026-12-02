# Phase 221-A — Reference Snapshot Structure and Trust-Boundary Assessment

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: Phase 221

## Purpose

Record what can be mechanically inventoried from the repository's reconstructed catalog snapshot while preserving its explicit non-authoritative status. This supplemental review does not promote the snapshot into a source of truth and does not authorize its SQL to be used as the clean-install baseline.

## Source trust boundary

The inspected artifact declares in its own header that it is a generated live-catalog snapshot, not historical migration source, and is not approved for direct production application. It also explicitly omits table grants and default privileges and warns that the live project's client-role grants included TRUNCATE. These are decisive limitations.

Therefore:
- The snapshot may be used as a comparison checklist and, after separate review, as an input to disposable-only compatibility experiments.
- It must not be copied wholesale into the bootstrap artifact.
- Its omissions cannot be interpreted as "no grants" or "no default privileges".
- Its live-catalog state cannot prove intended constraints, historical ordering, original function semantics, or the complete desired security model.
- A successful execution of this artifact in a test harness would prove only that this snapshot can execute in that harness, not that it is the approved application baseline.

## Mechanical inventory of the snapshot

The source-level parser found:

| Object category | Count | Interpretation |
|---|---:|---|
| Public application tables | 14 | Candidate core relation set only |
| Table columns (line-level declarations) | 142 | Approximate syntactic count; not a reviewed type/constraint matrix |
| Foreign-key declarations | 26 | Candidate relationship graph; actions and tenant-key coverage require manual validation |
| Index declarations | 22 | Candidate index inventory; definitions/opclasses/predicates require review |
| RLS enable statements | 14 | All 14 candidate tables have ENABLE RLS in this artifact |
| FORCE RLS statements | 0 | Snapshot does not demonstrate FORCE RLS for any table |
| Policy declarations | 48 | Candidate policy set; predicates and role semantics require review |
| Function declarations | 8 | Candidate helper/trigger/RPC surface |
| Trigger declarations | 11 | Candidate trigger set; owner and execution context require review |
| Sequence declarations | 1 | Identity/sequence privilege contract still required |
| Explicit GRANT statements | 14 | Mostly schema/function grants; table grants and default privileges are intentionally omitted |

The table names in this snapshot align with the 14 candidate core relations listed in Phase 219/221. This alignment is a useful cross-check of relation naming only; it is not provenance or correctness evidence.

## Security findings that must remain open

1. **RLS is not FORCE RLS in the snapshot.** This does not automatically mean FORCE is required for every relation, but the final contract must explicitly decide per table and prove the effective behavior for owner, service, and runtime roles.
2. **Grant coverage is incomplete by design.** Since table grants and default privileges are omitted, effective privileges cannot be derived from this artifact. A separate exact role/object privilege matrix is mandatory.
3. **Policy text is only a candidate.** Every policy must be checked for tenant scoping, active membership, role vocabulary, INSERT WITH CHECK behavior, UPDATE old/new row checks, and cross-tenant composite-key consistency.
4. **Function security is incomplete.** Function declaration presence does not establish owner, SECURITY DEFINER status, fixed search_path, volatility, EXECUTE grants, or safe body semantics.
5. **Trigger behavior needs ownership review.** Each trigger must be tied to its function, event/timing, owner, and runtime role behavior.
6. **Foreign keys need semantic review.** The count alone does not establish that all organization-scoped references use composite tenant keys or that ON DELETE actions are safe for audit, billing, approval, and identity lifecycles.
7. **Extension contract is platform-specific.** The snapshot uses pgcrypto, uuid-ossp and vector in the extensions schema. Supported versions and schema placement must be verified against the disposable PostgreSQL 17/Supabase-compatible harness; no extension installation on the canonical project is permitted.
8. **Storage is outside this SQL snapshot's completeness boundary.** Bucket creation, object path ownership, MIME/size constraints and Storage RLS must be specified and tested separately.

## Consequence for the baseline decision

The snapshot is not sufficient to author a trustworthy clean-install baseline. The baseline authoring gate remains blocked until there is an independently approved contract for:
- all 14 candidate core tables at exact column/type/default/nullability/constraint level;
- full FK and unique/index semantics;
- RLS policies and FORCE-RLS decisions;
- complete effective grants, sequence privileges and default privileges;
- function and trigger ownership/security semantics;
- PostgreSQL 17 extension compatibility;
- Storage bucket and object policy behavior;
- all runtime Python persistence consumers.

The Phase 220 clean-install design remains valid as a target contract, but its implementation must consume an approved schema specification, not this snapshot directly.

## Gate

**Phase 221-A: reference snapshot inventory complete. Authoritative baseline contract: still open.**

No SQL was executed. No database or Supabase project was contacted. No baseline artifact, runner, migration, production write, deployment, merge, worker activation, or manual CI rerun was performed.

Next work: close the per-table column/FK/index matrix from trustworthy schema contracts and source-level consumers, then reconcile every policy/function/trigger/grant against the application authorization model. Keep the clean-install baseline `not_ready` until PostgreSQL 17 full-chain replay and strict verification pass.
