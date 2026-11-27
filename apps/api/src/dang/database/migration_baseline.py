from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def load_baseline_manifest(repo_root: Path) -> tuple[tuple[str, str], ...]:
    manifest_path = repo_root / "docs/database/baseline-migrations.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = payload.get("applied_baseline")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Baseline migration manifest must contain applied_baseline entries")

    parsed: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Baseline migration entries must be objects")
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


def missing_baseline_sources(repo_root: Path) -> tuple[tuple[str, str], ...]:
    migrations_dir = repo_root / "supabase/migrations"
    return tuple(
        (version, name)
        for version, name in load_baseline_manifest(repo_root)
        if not (migrations_dir / f"{version}_{name}.sql").is_file()
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify source files for applied canonical DANG baseline migrations")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any applied baseline source is missing")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()

    missing = missing_baseline_sources(args.repo_root)
    if missing:
        print("BLOCKED: applied canonical baseline migration sources are missing:")
        for version, name in missing:
            print(f"  - {version}_{name}.sql")
        print("Do not apply feature migrations to the canonical database until exact sources are recovered.")
        return 1 if args.strict else 0

    print("Verified: every applied canonical baseline migration has a tracked SQL source.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
