import json
import subprocess
import sys
from pathlib import Path

import pytest

from dang.database.migration_baseline import (
    load_baseline_manifest,
    migration_source_inventory,
    missing_active_baseline_sources,
    reconstructed_candidate_status,
)

LEGACY = [
    ("20261116100312", "dang_initial_private_schema"),
    ("20261116100324", "dang_security_and_fk_index_hardening"),
    ("20261116185828", "dang_auto_create_profile_on_signup"),
    ("20261126150525", "dang_multitenant_core_v1"),
    ("20261126150631", "dang_rls_hardening_and_fk_delete_scope"),
    ("20261126150925", "dang_rls_tenant_scoping_and_rag_v1"),
    ("20261126151030", "dang_rls_policy_performance_and_fk_indexes"),
]


def _write_manifest(tmp_path, *, legacy=None, active=None, deployment_status="not_ready"):
    directory = tmp_path / "docs/database"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "baseline-migrations.json").write_text(
        json.dumps({
            "legacy_applied_history": [
                {"version": version, "name": name}
                for version, name in (LEGACY if legacy is None else legacy)
            ],
            "active_baseline": [
                {"version": version, "name": name}
                for version, name in (active or [])
            ],
            "deployment_baseline": {
                "status": deployment_status,
                "path": "supabase/baseline/new-baseline.sql" if deployment_status == "ready" else None,
            },
        }),
        encoding="utf-8",
    )


def test_canonical_legacy_history_is_archived_but_not_active():
    root = Path(__file__).resolve().parents[1]
    manifest = load_baseline_manifest(root)
    assert tuple(
        (entry["version"], entry["name"])
        for entry in manifest["legacy_applied_history"]
    ) == tuple(LEGACY)
    assert manifest["active_baseline"] == []


def test_missing_legacy_sql_sources_do_not_block_active_development(tmp_path, monkeypatch, capsys):
    _write_manifest(tmp_path)
    (tmp_path / "supabase/migrations").mkdir(parents=True)
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--repo-root", str(tmp_path)]
    )

    from dang.database.migration_baseline import main

    assert main() == 0
    output = capsys.readouterr().out
    assert "audit-only and excluded from active checks" in output
    assert "NOT READY" in output
    assert "legacy applied migration sources are missing" not in output


def test_strict_gate_stays_closed_until_new_baseline_is_ready(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "scripts/check_migration_baseline.py", "--strict"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "new authoritative deployment baseline has not been approved" in result.stdout


def test_manifest_rejects_duplicate_legacy_versions(tmp_path):
    _write_manifest(tmp_path, legacy=[
        ("20261116100312", "first"),
        ("20261116100312", "first"),
    ])
    with pytest.raises(ValueError, match="duplicate"):
        load_baseline_manifest(tmp_path)


def test_manifest_rejects_invalid_version(tmp_path):
    _write_manifest(tmp_path, legacy=[("bad", "first")])
    with pytest.raises(ValueError, match="14-digit"):
        load_baseline_manifest(tmp_path)


def test_manifest_rejects_non_object_entry(tmp_path):
    directory = tmp_path / "docs/database"
    directory.mkdir(parents=True)
    (directory / "baseline-migrations.json").write_text(json.dumps({
        "legacy_applied_history": ["not-an-object"],
        "active_baseline": [],
        "deployment_baseline": {"status": "not_ready", "path": None},
    }))
    with pytest.raises(TypeError, match="entries.*objects"):
        load_baseline_manifest(tmp_path)


def test_manifest_rejects_overlap_between_legacy_and_active(tmp_path):
    entry = ("20261116100312", "dang_initial_private_schema")
    _write_manifest(tmp_path, active=[entry])
    with pytest.raises(ValueError, match="must not overlap"):
        load_baseline_manifest(tmp_path)


def test_migration_inventory_is_timestamp_ordered(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "20261128090000_second.sql").write_text("select 2;")
    (migrations / "20261128080000_first.sql").write_text("select 1;")
    assert migration_source_inventory(tmp_path) == (
        ("20261128080000", "first"),
        ("20261128090000", "second"),
    )


def test_migration_inventory_rejects_duplicate_timestamps(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "20261128090000_first.sql").write_text("select 1;")
    (migrations / "20261128090000_second.sql").write_text("select 2;")
    with pytest.raises(ValueError, match="Duplicate SQL migration timestamps"):
        migration_source_inventory(tmp_path)


def test_migration_inventory_rejects_malformed_sql_filename(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "not-a-migration.sql").write_text("select 1;")
    with pytest.raises(ValueError, match="Malformed SQL migration filenames"):
        migration_source_inventory(tmp_path)


def test_missing_active_baseline_source_is_reported_without_using_legacy_history(tmp_path):
    _write_manifest(
        tmp_path,
        active=[("20261202100000", "dang_new_baseline")],
        deployment_status="ready",
    )
    (tmp_path / "supabase/migrations").mkdir(parents=True)
    assert missing_active_baseline_sources(tmp_path) == (
        ("20261202100000", "dang_new_baseline"),
    )


def test_reconstructed_candidate_is_disposable_only_and_never_a_baseline(tmp_path):
    candidate = tmp_path / "supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql"
    candidate.parent.mkdir(parents=True)
    candidate.write_text(
        "-- NON-AUTHORITATIVE reconstructed baseline candidate\n"
        "-- NOT any of the seven historical migrations\n"
        "-- NOT APPROVED for production application\n"
        "select 1;\n",
        encoding="utf-8",
    )
    ok, message = reconstructed_candidate_status(tmp_path)
    assert ok is True
    assert "disposable validation only" in message


def test_reconstructed_candidate_requires_all_provenance_markers(tmp_path):
    candidate = tmp_path / "supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("-- reconstructed candidate\nselect 1;\n", encoding="utf-8")
    ok, message = reconstructed_candidate_status(tmp_path)
    assert ok is False
    assert "provenance markers" in message
