from __future__ import annotations

import argparse
import re
from pathlib import Path

_MIGRATION = re.compile(r"(?P<version>[0-9]{14}_[a-z0-9_]+\.sql)\Z")
_REFERENCE = re.compile(r"supabase/migrations/([0-9]{14}_[a-z0-9_]+\.sql)")
_SQL_TEST = re.compile(r"[a-z0-9_]+\.sql\Z")
_TEST_REFERENCE = re.compile(r"supabase/tests/([A-Za-z0-9_]+\.sql)")


def _workflow_files(workflows_dir: Path) -> list[Path]:
    if not workflows_dir.is_dir():
        raise FileNotFoundError(f"Workflow directory does not exist: {workflows_dir}")
    return sorted((*workflows_dir.glob("*.yml"), *workflows_dir.glob("*.yaml")))


def check_workflow_coverage(repo_root: Path) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    migrations_dir = repo_root / "supabase/migrations"
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"Migration directory does not exist: {migrations_dir}")

    migrations: set[str] = set()
    for path in migrations_dir.glob("*.sql"):
        if not _MIGRATION.fullmatch(path.name):
            raise ValueError(f"Malformed SQL migration filename: {path.name}")
        migrations.add(path.name)

    references: set[str] = set()
    for workflow in _workflow_files(repo_root / ".github/workflows"):
        references.update(_REFERENCE.findall(workflow.read_text(encoding="utf-8")))

    missing = tuple(sorted(migrations - references))
    stale = tuple(sorted(references - migrations))
    return tuple(sorted(migrations)), missing, stale


def check_sql_test_coverage(repo_root: Path) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    tests_dir = repo_root / "supabase/tests"
    if not tests_dir.is_dir():
        raise FileNotFoundError(f"SQL test directory does not exist: {tests_dir}")

    tests: set[str] = set()
    for path in tests_dir.glob("*.sql"):
        if not _SQL_TEST.fullmatch(path.name):
            raise ValueError(f"Malformed SQL test filename: {path.name}")
        tests.add(path.name)

    references: set[str] = set()
    for workflow in _workflow_files(repo_root / ".github/workflows"):
        references.update(_TEST_REFERENCE.findall(workflow.read_text(encoding="utf-8")))

    missing = tuple(sorted(tests - references))
    stale = tuple(sorted(references - tests))
    return tuple(sorted(tests)), missing, stale


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ensure every active SQL migration and contract test is covered by GitHub Actions"
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[5])
    args = parser.parse_args()

    try:
        migrations, missing, stale = check_workflow_coverage(args.repo_root)
        sql_tests, missing_tests, stale_tests = check_sql_test_coverage(args.repo_root)
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"BLOCKED: {exc}")
        return 1

    print(f"Verified: {len(migrations)} active SQL migrations have valid filenames.")
    print(f"Verified: {len(sql_tests)} SQL contract test files have valid filenames.")
    if missing:
        print("BLOCKED: active migrations are not referenced by any GitHub Actions workflow:")
        for name in missing:
            print(f"  - {name}")
    if stale:
        print("BLOCKED: workflows reference migration files that do not exist:")
        for name in stale:
            print(f"  - {name}")
    if missing_tests:
        print("BLOCKED: SQL contract tests are not referenced by any GitHub Actions workflow:")
        for name in missing_tests:
            print(f"  - {name}")
    if stale_tests:
        print("BLOCKED: workflows reference SQL contract tests that do not exist:")
        for name in stale_tests:
            print(f"  - {name}")
    if missing or stale or missing_tests or stale_tests:
        return 1

    print("Verified: every active SQL migration is referenced by at least one GitHub Actions workflow.")
    print("Verified: every SQL contract test is referenced by at least one GitHub Actions workflow.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
