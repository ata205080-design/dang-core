# Phase 217 — Strict Baseline Gate and Recovery Readiness Verification

Date: 2026-12-01  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: `8ea0c34fb12176b731523ed00fefe75488a25039`  
Scope: source-level verification of the migration baseline manifest, checker, tests, and current tracked migration inventory. The seven original sources were not supplied, so byte/provenance verification and PostgreSQL replay were not attempted.

## Result

**Recovery remains blocked. The strict gate is correctly designed to reject the current incomplete historical baseline.**

The current branch tree at the reviewed commit contains 47 tracked SQL migration files under `supabase/migrations/`. The baseline manifest independently enumerates seven previously applied canonical migrations whose exact source files are absent.

This is a repository-tree/source inspection, not an execution of the strict checker and not a database equivalence check.

## Verified manifest

`docs/database/baseline-migrations.json` identifies canonical project ref `xxcofgrqofonjqrckkze` and lists exactly seven applied baseline source names/versions:

- `20261116100312_dang_initial_private_schema.sql`
- `20261116100324_dang_security_and_fk_index_hardening.sql`
- `20261116185828_dang_auto_create_profile_on_signup.sql`
- `20261126150525_dang_multitenant_core_v1.sql`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

The manifest loader enforces:
- a non-empty list of object entries;
- 14-digit timestamp versions;
- lowercase identifier names;
- unique entries;
- timestamp-sorted order.

## Verified strict checker behavior (source review)

`apps/api/src/dang/database/migration_baseline.py`:
- inventories SQL filenames and rejects malformed names;
- rejects duplicate 14-digit timestamps;
- checks each manifest entry for a non-empty source file;
- rejects sources whose first 20 lines contain explicit non-authoritative candidate markers;
- reports missing applied baseline sources;
- exits non-zero under `--strict` while any source is missing.

The wrapper `scripts/check_migration_baseline.py` invokes this module.

## Verified regression tests (source review)

`tests/test_migration_baseline.py` and `tests/test_migration_baseline_guard.py` include checks for:
- strict failure when a baseline source is missing;
- non-strict reporting behavior;
- rejection of empty placeholder files;
- exact seven-entry canonical manifest;
- explicit absence of all seven files;
- strict release-gate non-zero result;
- malformed and duplicate migration timestamp rejection;
- rejection of reconstructed schema candidates;
- acceptance of a normal source fixture in a temporary test directory.

These are test definitions inspected in source. Their existence is not presented as a claim that the latest CI run has completed.

## Important limits

The source guard is a useful release gate, not a cryptographic provenance system. A non-empty SQL file with no candidate marker can pass the local file-presence check. Therefore recovery acceptance still requires external provenance, preserved original bytes, independent SHA-256 comparison, and review of the trusted source location.

The current count of 47 refers only to tracked feature SQL sources visible in the reviewed repository tree. It does not represent the complete historical migration chain because the seven baseline files remain absent.

## CI status observed for parent Phase 216

At the time of this report:
- Squid Runtime: success (both observed runs)
- Durable Run PostgreSQL Contract: success
- Google Play RTDN Ordering: success
- Python Quality: two runs still in progress

No manual workflow rerun was triggered. The pending Python Quality results must be polled before declaring the Phase 216 CI set complete.

## Gate decision

- Do not create empty placeholders for the seven files.
- Do not copy or rename unrelated SQL files into the baseline names.
- Do not reconstruct from current schema or Supabase migration ledger.
- Do not run feature migrations against the canonical project.
- Do not connect AgentCore to Durable Run or activate account deletion.
- Keep PR #7 open, Draft, unmerged, and on the existing base branch.

## Required next input

The original seven files must be supplied from the trusted developer workstation or an authoritative backup. Until then, Phase 217 can verify only the repository-side guard and readiness contract; it cannot complete byte-level recovery validation or disposable PostgreSQL 17 replay.

## Next phase

**Phase 218 — Receive and provenance-verify the seven original baseline SQL files.** Once supplied, calculate hashes, inspect original source provenance, reconcile the migration chain, and only then run strict baseline and disposable PostgreSQL 17 tests.


## Supplemental GitHub recovery sweep

After the initial source review, the connected GitHub repository was searched again for recoverable copies:

- Enumerated all 15 advertised branch heads; the pagination cursor returned no additional branches.
- Inspected all seven open PRs' changed-file lists (including the current Draft PR #7); none contains any of the seven baseline filenames.
- Queried the exact path history for each of the seven filenames on the default branch; all seven returned zero commits.
- Ran GitHub code search for each exact filename; no matches.
- Ran GitHub commit search for the initial private-schema migration description; no matches.
- The repository has no advertised tag refs.

These results establish that the connected GitHub repository exposes no recoverable copy through its current branch trees, open PR file changes, default-branch path history, exact-name code search, or the checked commit search. They do not prove that no deleted/unadvertised Git object, external fork, local reflog, local unreachable object, or private backup exists.

**Decision:** there is no safe source to restore from in the GitHub data currently accessible to this connection. The seven SQL files must not be fabricated from schema snapshots or replaced with unrelated migrations. The only acceptable next source is a trusted local repository object/backup or another authoritative source whose provenance and bytes can be verified.
