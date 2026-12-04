# Phase 226 — Clean-Install Baseline and CI Evidence Audit

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Reviewed head: `935b99e52f8048b7e47858b82e2dd08d7788f4f9`

## Outcome

**Phase 226 audit is complete. The repository's migration inventory and current CI evidence are verified; deployment baseline readiness remains blocked.**

This phase is a read-only repository audit plus documentation. It does not create or apply SQL, alter a database, change Firebase identity behavior, merge a PR, or deploy.

## 1. Corrected legacy migration interpretation

The accepted policy in `docs/database/legacy-migration-history-policy.md` and `supabase/migrations/README.md` supersedes any earlier planning language that suggested recovering seven historical SQL source files.

- Seven applied migration version/name records are audit-only metadata.
- Their canonical migration-ledger history is retained for audit.
- They are excluded from active source checks, new clean installs, tests, and future migration planning.
- They must not be reconstructed or inserted into the active migration directory merely to satisfy the new development lineage.

The new lineage requires a separately designed and reviewed authoritative clean-install baseline. The existing reconstructed catalog candidate remains disposable-only and is explicitly incomplete, including omitted table grants and `ALTER DEFAULT PRIVILEGES`.

## 2. Verified active migration and SQL test inventory

The latest successful Python Quality run reports:

- 53 active timestamped SQL migrations with valid, unique filenames.
- 32 SQL contract test files with valid filenames.
- Every active SQL migration is referenced by at least one GitHub Actions workflow.
- Every SQL contract test is referenced by at least one GitHub Actions workflow.
- 7 legacy migration records are audit-only and excluded from active checks.
- The migration baseline checker reports `NOT READY`, as expected, because no authoritative deployment baseline has been approved and replay-tested.

The CI PostgreSQL fixture is a deliberately limited feature-contract bootstrap. It is not a full clean-install replay and must not be represented as one.

## 3. Latest verified CI evidence

All four runs below completed successfully on head `935b99e52f8048b7e47858b82e2dd08d7788f4f9`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47131055900 | success |
| Durable Run PostgreSQL Contract | 47131056081 | success |
| Squid Egress Proxy Runtime | 47131056147 | success |
| Google Play RTDN Ordering SQL | 47131044252 | success |

Python Quality log evidence:

- `pytest -q`: 1,175 passed.
- `ruff check apps tests scripts`: all checks passed.
- Redis chat quota integration: atomic concurrent limit, tenant/user isolation, hashed keys and expiry verified.
- Feature-owned table audit: RLS and anon/PUBLIC table access checked for all 20 feature-owned tables.
- RPC callsite gate: static literal checks passed.
- Migration baseline checker: 53 active feature SQL sources valid; deployment baseline remains NOT READY.

Squid runtime workflow executed native Squid configuration and live proxy security probes. Durable Run PostgreSQL workflow applied the covered feature migrations and passed the durable-run, lease, suspension, resume, operation-ledger and outbox contract checks. RTDN workflow passed service-role, ordering, binding lookup and tenant-resolution checks.

## 4. Remaining blockers — no false production-readiness claim

1. **Authoritative clean-install baseline:** `active_baseline` is empty and `deployment_baseline.status` is `not_ready`. The reconstructed catalog candidate is not an acceptable substitute.
2. **Firebase identity and RLS trust boundary:** Firebase UIDs are strings; current Supabase identity, user columns, actor RPC parameters and RLS assumptions are UUID-oriented. A verified Firebase identity must become a trusted database authorization context without allowing client-supplied UID, organization or role.
3. **Membership lifecycle:** the Firebase chat path still uses the temporary environment-backed membership allow-list. Production requires database-backed membership, revocation and role-change enforcement.
4. **Durable Run foreground integration:** the infrastructure contracts are tested, but AgentCore still needs end-to-end creation, lease, checkpoint and restart-safe resume wiring.
5. **Live Gemini verification:** mocked tests do not replace a real API smoke test. Live Gemini verification must use the repository's protected Actions secret; never put API keys in source or chat.

## 5. Required next sequence

1. Approve the Firebase identity/RLS trust-boundary design before schema conversion.
2. Define the intended new clean-install schema from the current product contract, including auth model, tables, FKs, indexes, functions, triggers, RLS, grants, default privileges and Storage policies.
3. Build and independently review the authoritative baseline; keep all seven legacy records audit-only.
4. Replay the baseline plus all ordered feature migrations on a fresh disposable PostgreSQL 17 database.
5. Inspect effective grants, RLS behavior, tenant isolation and SQL catalog parity.
6. Convert only user identity columns and actor parameters if the chosen identity contract requires it; preserve UUID resource IDs.
7. Replace the environment membership stub only after revocation, role-change and cross-tenant tests pass.
8. Complete foreground Durable Run wiring and real Gemini smoke tests.
9. Require strict baseline gate and explicit release approval before any deployment.

## Gate

**Phase 226: PASS — migration policy interpretation, active inventory and current CI evidence verified.**

**Deployment gate: BLOCKED — authoritative clean-install baseline and Firebase identity/RLS contract are not complete.**

No canonical database was accessed or changed. No migration was applied. No PR was merged. No deployment was performed.
