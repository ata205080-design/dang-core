# Phase 220 — Clean-Install Bootstrap Contract and Runner Design

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Input: Phases 218 and 219

## 1. Scope and status

This phase defines the proposed contract for installing a new DANG application database from a reviewed baseline, then applying the existing feature migrations in timestamp order.

This is a design-only phase. It does not create baseline SQL, a runner, a manifest, or a marker table. It does not execute SQL, contact Supabase, run CI manually, deploy, merge, or activate workers. The canonical Supabase project remains outside the permitted target set.

**Decision:** keep the clean-install baseline as a separately versioned bootstrap artifact, outside `supabase/migrations/`. Keep the 52 timestamped feature migrations in their existing directory and apply them only after a successful baseline bootstrap.

The baseline remains `not_ready` until implementation and all Phase 222/223 evidence is complete.

## 2. Proposed repository layout

The following paths are proposed for implementation and are not created by this phase:

```text
supabase/
  bootstrap/
    v1/
      baseline.sql
      manifest.json
scripts/
  bootstrap_database.py
  apply_feature_migrations.py
```

Responsibilities:

- `baseline.sql`: application-owned foundational DDL only. It must be generated from the approved relation/function/policy/grant contract, not copied wholesale from a catalog snapshot or a test fixture.
- `manifest.json`: immutable artifact identity and compatibility metadata (schema version, artifact path, SHA-256, minimum/maximum supported PostgreSQL major version, required extensions and versions, platform prerequisites, expected application-owned objects, and a dependency-contract revision).
- `bootstrap_database.py`: fail-closed preflight, target identity checks, advisory lock, checksum verification, transactional application, bootstrap marker, and structured result.
- `apply_feature_migrations.py`: controlled orchestration of the repository's timestamped feature migration set after baseline success. It must use the supported Supabase migration-history mechanism selected and validated during implementation; it must not invent a parallel production migration ledger.

The baseline must never be copied into, symlinked into, or renamed as a timestamped file under `supabase/migrations/`.

## 3. Target identity and authorization contract

The runner must require all of the following before it can perform a write:

1. An explicit command such as `bootstrap_database.py apply`; no implicit apply on import, startup, API boot, worker boot, or CI test collection.
2. An explicit affirmative flag (proposed: `--confirm-clean-install`).
3. An explicit target classification (proposed: `--target-kind disposable` for all automated tests; a future separately approved non-production target class may be added only after review).
4. A dedicated target DSN supplied through a dedicated environment variable such as `DANG_BOOTSTRAP_DATABASE_URL`. Generic `DATABASE_URL`, `PGHOST`, or ambient developer connection settings must not be silently selected.
5. A target identity check against the parsed server/database identity and, for Supabase targets, the project reference derived from the verified host. The canonical project reference `xxcofgrqofonjqrckkze` is an unconditional deny target for this runner.
6. TLS certificate/hostname verification for remote connections. Do not downgrade to an unverified connection to make bootstrap succeed.

The runner must reject production-like target classifications, the canonical project, missing/ambiguous target identity, a DSN that cannot be parsed safely, and any target whose identity cannot be verified. No override flag may bypass the canonical-project deny rule.

Secrets must never be printed, included in exception strings, command output, artifacts, or CI logs. Output may include a redacted host/project identifier and database name only after validation.

## 4. Read-only preflight and clean-target definition

Preflight is read-only and completes before acquiring permission to apply DDL. It must collect and validate:

- PostgreSQL server version and required extension availability/version.
- Current database and server identity, connection encryption, and effective execution role.
- Presence/absence of the bootstrap marker and the expected baseline object fingerprint.
- Application-owned schemas, relations, sequences, types, functions, triggers, policies, and extensions.
- Platform-managed schemas and objects that are expected to exist on a Supabase target.
- Any existing feature-migration history or application-owned object that would make this an upgrade rather than a clean install.

A clean target is not defined as a literally empty PostgreSQL catalog. It is defined by a versioned, explicit allowlist of platform-managed prerequisites plus the absence of all DANG application-owned objects and feature-migration state. The allowlist must be exact and reviewed; broad schema-name-only exclusions are insufficient.

Reject the target if:
- Any unexpected application-owned relation, schema, function, trigger, policy, or migration-history entry exists.
- Any baseline object exists without a matching trusted bootstrap marker.
- The marker exists but its artifact identity/checksum, schema version, or object fingerprint differs.
- Feature migrations have already been applied but the bootstrap marker is absent.
- Required platform prerequisites are missing or incompatible.
- The target cannot be proven clean with the catalog queries available.

No automatic cleanup, DROP, TRUNCATE, schema reset, or destructive repair is permitted. A rejected target requires a separately reviewed recovery plan.

## 5. Bootstrap marker and integrity contract

The implementation should create a private, application-owned marker only as part of the successful bootstrap transaction. Proposed logical fields:

- Stable bootstrap ID and schema version.
- Exact artifact relative path and SHA-256 digest.
- Manifest SHA-256 digest.
- PostgreSQL server major version and required extension versions observed at apply time.
- Runner version and dependency-contract revision.
- Applied timestamp and a generated installation UUID.

The marker must be inaccessible to `anon` and `authenticated`; only the narrowly authorized database owner/bootstrap role may write it. Runtime application roles receive no direct mutation privileges.

Checksum rules:

- Compute SHA-256 from the exact artifact bytes read from the checked-out repository; do not normalize line endings or whitespace before hashing.
- Validate the manifest digest before opening a write transaction.
- Refuse a manifest/artifact mismatch, missing digest, unexpected path, symlink/path traversal, or artifact outside the approved repository root.
- A matching marker alone is not enough for repeat-run success: compare the expected baseline object fingerprint as well.
- Exact marker + exact artifact + exact object fingerprint returns a documented `already_applied_exact_match` no-op result.
- Any mismatch fails closed; never overwrite the marker or silently reapply.

## 6. Transaction, locking, and failure semantics

The bootstrap operation must:

1. Complete read-only preflight.
2. Open a dedicated transaction on the verified target.
3. Acquire a stable transaction-scoped PostgreSQL advisory lock for the DANG bootstrap identity.
4. Re-run race-sensitive target and marker checks after acquiring the lock.
5. Apply the baseline SQL.
6. Verify required objects, ownership, RLS state, policies, grants, function attributes, and critical constraints from the approved manifest contract.
7. Write the bootstrap marker as the final database mutation.
8. Commit only after every verification succeeds.

Any SQL error or verification failure must roll back the transaction, including the marker. Do not split core DDL across autocommit statements. If an operation cannot participate in the transaction (for example, an external Supabase Storage API operation), it must be a separately designed, idempotent provisioning stage with its own state and compensation/retry contract; it must not be disguised as part of the atomic SQL bootstrap.

Concurrent bootstrap attempts must serialize on the advisory lock. The second process must re-check state after obtaining the lock and return exact no-op only when the marker and object fingerprint fully match. A stale or mismatched state is a hard failure.

The runner must not attempt automatic rollback by issuing compensating DROP statements after a partial commit. Atomic database rollback is the required failure mechanism for the SQL baseline.

## 7. Feature-migration orchestration

After bootstrap returns a verified success or exact-match no-op, the clean-install workflow may proceed to feature migrations.

Required behavior:

- Enumerate only valid timestamped `.sql` files in `supabase/migrations/`; reject malformed names and duplicate timestamps.
- Use deterministic ascending timestamp order and record the exact ordered file set and per-file SHA-256 values in the run evidence.
- Apply using the official Supabase migration-history workflow chosen in implementation. The workflow must be tested on a disposable Supabase-compatible environment before use; do not assume that raw `psql` execution is equivalent to Supabase migration tracking.
- Stop at the first failed migration. Do not continue to later migrations, rewrite history, or automatically repair the schema.
- Never mark a migration as applied before its SQL succeeds.
- Do not silently skip a migration because an object already exists; migration idempotency is governed by each migration's reviewed SQL and the migration system's history.
- Confirm the complete expected migration set is applied and that the migration-history table agrees with the repository inventory.
- Keep baseline identity/checksum separate from timestamped feature migration history.

The existing selective PostgreSQL CI sequence is useful evidence for individual feature contracts, but it is not proof that all feature migrations apply successfully in a single clean-install sequence. Phase 222 must provide that end-to-end replay evidence.

## 8. Supabase platform prerequisites and Storage

The SQL baseline owns only DANG application schemas and objects. It must not create or replace Supabase-managed Auth schemas/tables, platform roles, or platform-owned objects.

The PostgreSQL 17 harness may provide explicit test-only stubs for platform roles, `auth.users`, `auth.uid()`, and other required platform contracts. Harness fixtures must be clearly separated from the production baseline and must not be treated as evidence that the actual Supabase platform contract is identical without verification.

The `dang-knowledge` Storage bucket and object policies require a separate platform-resource contract. The implementation must decide whether provisioning is a pre-bootstrap prerequisite or a post-bootstrap stage, verify its idempotency and tenant/object ownership rules, and record its evidence. A successful SQL bootstrap alone must not claim Storage readiness.

Extensions must be checked for supported PostgreSQL 17/Supabase versions and exact schema placement. Extension creation and grants must be explicit and least-privileged; do not grant all functions or types in an extension schema to client roles as a shortcut.

## 9. CLI and environment behavior

The implementation must expose separate, explicit operations:

- `preflight`: read-only target and artifact checks; no DDL.
- `apply`: requires all target confirmation controls and runs the atomic bootstrap.
- `verify`: read-only marker, checksum, object-fingerprint, ownership, RLS and grant checks.
- `status`: reports readiness without exposing credentials.

The CLI must return non-zero for invalid target identity, dirty target, missing platform prerequisite, checksum mismatch, partial state, unsupported PostgreSQL/extension version, lock timeout, failed SQL, failed post-apply verification, or migration-history mismatch.

No default target is allowed. No automatic fallback from a missing dedicated DSN to a connected Supabase project is allowed. CI must use an ephemeral PostgreSQL 17 service/database created for that job and destroyed after the job. No CI secret may point to the canonical project.

## 10. Required tests before implementation can be accepted

The runner and artifact must eventually pass at least these disposable PostgreSQL 17 scenarios:

1. Empty supported harness: preflight succeeds; apply succeeds; marker and object fingerprint verify.
2. Exact second invocation: returns exact no-op and changes no catalog state.
3. Modified SQL with stale manifest digest: rejected before DDL.
4. Modified manifest digest: rejected before DDL.
5. Existing DANG table without marker: rejected without mutation.
6. Existing marker with different checksum/schema version: rejected without mutation.
7. Marker with missing or altered baseline object: rejected without mutation.
8. Unexpected application schema/function/policy: rejected without mutation.
9. Missing or unsupported extension/platform prerequisite: rejected before DDL.
10. Wrong project reference, canonical project reference, or unverified remote target: rejected before DDL.
11. Two concurrent apply processes: one applies; the other observes exact-match state after lock and exits safely.
12. Injected SQL failure at multiple points: transaction rolls back and no success marker remains.
13. Connection loss before commit: no partial baseline is accepted; subsequent preflight classifies state safely.
14. Failure during post-apply verification: transaction rolls back.
15. Feature migration failure: stops at the failing migration; later migrations remain unapplied.
16. Complete clean install: baseline plus all 52 feature migrations apply in timestamp order and all SQL contract suites pass.
17. RLS/tenant isolation, effective grants, function ownership/search_path, sequence privileges, extension placement, Storage policies and cross-tenant FK invariants are verified.
18. CI environment guard proves no connection attempt can target the canonical Supabase project.

## 11. Phase gates and handoff

| Gate | Required evidence | Status |
|---|---|---|
| Baseline contract matrix | Exact columns, keys, FK graph, RLS, grants, function ownership/search paths, extensions and Storage contract | Open; prerequisite to SQL authoring |\n| Baseline artifact location and separation | Path remains outside `supabase/migrations/` | Design defined |
| Target identity and explicit authorization | Dedicated DSN, confirmation, canonical target deny rule | Design defined |
| Clean-target preflight | Exact platform allowlist and catalog inventory | Design defined; implementation pending |
| Artifact integrity | Manifest and exact-byte SHA-256 | Design defined; implementation pending |
| Atomic apply and marker | Advisory lock, transaction, post-apply verification | Design defined; implementation pending |
| Repeat invocation | Exact no-op only for marker + checksum + fingerprint match | Design defined; implementation pending |
| Feature migration history | Official Supabase history workflow validated on disposable target | Open |
| Storage provisioning | Separate bucket/policy contract | Open |
| PostgreSQL 17 replay | Baseline + all 52 migrations + SQL suites | Open |
| Strict readiness gate | Checker validates all artifacts and replay evidence | Open |

The Phase 219 inventory showed that the relation/family map is not yet a complete column-, constraint-, policy-, grant- and function-level contract. Therefore the next work is deliberately gated as follows:\n\n- **Phase 221 — close the database contract matrix:** finish exact columns/types, full FK and delete graph, RLS policy matrix, effective grants and sequence privileges, function owner/search-path inventory, extension compatibility, Storage provisioning contract, and full Python-tree dynamic table/RPC scan.\n- **Phase 222 — implement baseline and bootstrap runner:** author the reviewed baseline artifact, manifest, marker, preflight and runner; extend the strict checker without changing readiness to `ready`.\n- **Phase 223 — PostgreSQL 17 clean-install replay:** bootstrap a disposable harness, apply all 52 feature migrations in timestamp order, and run all SQL/security suites including failure and concurrency cases.\n- **Phase 224 — strict gate and freeze:** require machine-verifiable evidence for the artifact, runner, replay, migration history, RLS/grants and Storage contract before any readiness transition.\n\nThe runner may be developed alongside the matrix only where its behavior is independent of the final schema. It must not be treated as production-ready until the matrix is approved and the full replay passes.

## Gate result

**Phase 220 design contract: complete. Implementation: not started. Deployment baseline: not ready.**

No canonical Supabase connection or database operation was made. No production migration, deployment, merge, worker activation, or manual CI rerun was performed.
