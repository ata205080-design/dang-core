from __future__ import annotations

import json
import sys
from pathlib import Path

from dang.database.migration_baseline import deployment_baseline_content_contract_error


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    manifest_path = repo_root / "docs/database/baseline-migrations.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    candidate_manifest = dict(manifest)
    deployment = dict(candidate_manifest["deployment_baseline"])
    deployment["status"] = "ready"
    deployment["path"] = "supabase/baseline/clean_install_candidate_2026-12-03.sql"
    candidate_manifest["deployment_baseline"] = deployment

    error = deployment_baseline_content_contract_error(
        repo_root,
        candidate_manifest,
        allow_non_authoritative_candidate=True,
    )
    if error:
        print(f"BLOCKED: disposable clean-install candidate: {error}")
        return 1

    print(
        "PASS: disposable clean-install candidate satisfies core table, RLS, "
        "extension, private helper, and default ACL content contracts."
    )
    print("NOTE: this does not approve the candidate as the authoritative deployment baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
