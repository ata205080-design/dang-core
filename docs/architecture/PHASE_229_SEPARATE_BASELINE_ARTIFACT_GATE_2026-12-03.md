# Phase 229 — Separate Clean-Install Baseline Artifact Gate

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Reviewed head: `7efa478453d8a3f9b59d33d88f90132da934edfc`

## Change implemented

The baseline readiness checker now validates the deployment bootstrap artifact through `deployment_baseline.path` as a separate repository artifact, rather than assuming it is an ordinary timestamped feature migration.

The validator fails closed when a declared ready artifact:
- is missing or empty;
- is marked non-authoritative or disposable-only;
- is placed inside `supabase/migrations/`;
- uses an absolute path or parent-directory traversal;
- resolves outside the repository, including through a symlink.

Existing active feature migration inventory and optional active-baseline source checks remain separate. The current manifest remains `deployment_baseline.status = not_ready` and `path = null`.

## Tests added

Five focused tests cover:
1. A valid separate bootstrap artifact.
2. Missing artifact.
3. Attempt to place the artifact inside the feature migration directory.
4. Parent-directory path traversal.
5. Reuse of the non-authoritative reconstructed candidate.

A diagnostic-order compatibility issue surfaced in the first CI run. The checker was adjusted to preserve the established active-baseline-missing diagnostic before reporting the new deployment-artifact error. The rerun passed.

## CI evidence on reviewed head

All four required workflows completed successfully on `7efa478453d8a3f9b59d33d88f90132da934edfc`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47148110093 | success |
| Google Play RTDN Ordering SQL | 47148095736 | success |
| Durable Run PostgreSQL Contract | 47148110102 | success |
| Squid Egress Proxy Runtime | 47148110210 | success |

Python Quality evidence:
- 1,180 tests passed.
- 85 SQL contract tests passed.
- Ruff lint: all checks passed.
- 53 active feature SQL sources passed filename/timestamp inventory validation.
- Disposable PostgreSQL 17 migration contract steps completed successfully.

## Remaining gate

The checker correctly continues to report:

`NOT READY: a new authoritative deployment baseline has not been approved and replay-tested.`

This phase does **not** create the baseline SQL, bootstrap runner, checksum marker, or clean-install replay evidence. The 53-migration feature contract workflow still uses its documented disposable bootstrap fixture; it is not a full clean-install replay from an authoritative baseline.

## Scope and safety

- No migration was applied to the canonical Supabase project.
- No live database was queried or changed.
- No deployment, worker activation, or PR merge occurred.
- PR #8 remains open.

## Gate result

**Phase 229 implementation and CI gate: PASS.**
**Authoritative clean-install deployment baseline: BLOCKED / NOT READY.**

Next: complete the full baseline object/dependency matrix, then implement the external one-time bootstrap runner and checksum/preflight contract before drafting authoritative SQL.
