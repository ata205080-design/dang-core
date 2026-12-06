from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

_MIGRATION_FILENAME = re.compile(r"(?P<version>[0-9]{14})_(?P<name>[a-z0-9_]+)\.sql\Z")


def _load_manifest(repo_root: Path) -> dict[str, object]:
    manifest_path = repo_root / "docs/database/baseline-migrations.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("Baseline migration manifest must be a JSON object")
    return payload


def load_baseline_manifest(repo_root: Path) -> tuple[tuple[str, str], ...]:
    payload = _load_manifest(repo_root)
    entries = payload.get("applied_baseline")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Baseline migration manifest must contain applied_baseline entries")

    parsed: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise TypeError("Baseline migration entries must be objects")
        version, name = entry.get("version"), entry.get("name")
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]{14}", version):
            raise ValueError("Baseline migration version must be a 14-digit timestamp")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_]+", name):
            raise ValueError("Baseline migration name must be a lowercase identifier")
        parsed.append((version, name))

    if len(parsed) != len(set(parsed)):
        raise ValueError("Baseline migration manifest contains duplicate entries")
    if parsed != sorted(parsed):
        raise ValueError("Baseline migration manifest must be timestamp ordered")
    return tuple(parsed)


def load_manifest_project_ref(repo_root: Path) -> str | None:
    project_ref = _load_manifest(repo_root).get("project_ref")
    if project_ref is not None and (
        not isinstance(project_ref, str) or not project_ref.strip()
    ):
        raise ValueError("Baseline manifest project_ref must be a non-empty string")
    return project_ref


def _has_tracked_source(path: Path) -> bool:
    """Reject missing and zero-byte migration source files."""
    return path.is_file() and path.stat().st_size > 0


def missing_baseline_sources(repo_root: Path) -> tuple[tuple[str, str], ...]:
    migrations_dir = repo_root / "supabase/migrations"
    return tuple(
        (version, name)
        for version, name in load_baseline_manifest(repo_root)
        if not _has_tracked_source(migrations_dir / f"{version}_{name}.sql")
    )


def migration_source_inventory(repo_root: Path) -> tuple[tuple[str, str], ...]:
    """Return timestamp-ordered SQL sources, rejecting ambiguous migration history."""
    migrations_dir = repo_root / "supabase/migrations"
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"Migration directory does not exist: {migrations_dir}")

    parsed: list[tuple[str, str]] = []
    malformed: list[str] = []
    for path in migrations_dir.glob("*.sql"):
        match = _MIGRATION_FILENAME.fullmatch(path.name)
        if match is None:
            malformed.append(path.name)
            continue
        parsed.append((match.group("version"), match.group("name")))

    if malformed:
        raise ValueError("Malformed SQL migration filenames: " + ", ".join(sorted(malformed)))
    versions = [version for version, _ in parsed]
    duplicates = sorted({version for version in versions if versions.count(version) > 1})
    if duplicates:
        raise ValueError("Duplicate SQL migration timestamps: " + ", ".join(duplicates))
    return tuple(sorted(parsed))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify source files for applied canonical DANG baseline migrations"
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Exit non-zero if a baseline source is missing, the project target mismatches, "
            "or a reconstructed baseline has not passed clean replay"
        ),
    )
    parser.add_argument(
        "--expected-project-ref",
        help="Expected Supabase project ref for this baseline manifest",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[5],
    )
    args = parser.parse_args()

    try:
        inventory = migration_source_inventory(args.repo_root)
    except (FileNotFoundError, ValueError) as exc:
        print(f"BLOCKED: {exc}")
        return 1
    print(f"Verified: {len(inventory)} SQL migration sources have valid, unique timestamps.")

    if args.expected_project_ref:
        try:
            actual_project_ref = load_manifest_project_ref(args.repo_root)
        except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
            print(f"BLOCKED: cannot verify baseline manifest project_ref: {exc}")
            return 1 if args.strict else 0
        if actual_project_ref != args.expected_project_ref:
            print(
                "BLOCKED: baseline manifest project_ref "
                f"{actual_project_ref!r} does not match expected target "
                f"{args.expected_project_ref!r}."
            )
            if args.strict:
                return 1

    missing = missing_baseline_sources(args.repo_root)
    if missing:
        print("BLOCKED: applied canonical baseline migration sources are missing:")
        for version, name in missing:
            print(f"  - {version}_{name}.sql")
        print("Do not treat the baseline as rebuildable until every source file is present.")
        return 1 if args.strict else 0

    try:
        manifest = _load_manifest(args.repo_root)
    except (FileNotFoundError, TypeError, json.JSONDecodeError) as exc:
        print(f"BLOCKED: cannot read baseline source provenance: {exc}")
        return 1 if args.strict else 0

    provenance = manifest.get("source_provenance")
    replay_verified = manifest.get("replay_verified") is True

    if provenance == "reconstructed_from_live_schema":
        print(
            "Source provenance: reconstructed from the canonical DANG live catalog; "
            "not the original historical SQL byte stream."
        )
        if not replay_verified:
            print(
                "BLOCKED: reconstructed baseline files have not yet passed the clean "
                "PostgreSQL replay gate."
            )
            return 1 if args.strict else 0
        print("Verified: reconstructed baseline clean replay is recorded as passing.")
    elif provenance != "original_recovered":
        print(f"BLOCKED: unsupported or missing baseline source provenance: {provenance!r}.")
        return 1 if args.strict else 0

    print("Verified: all seven applied baseline versions have tracked SQL source files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
