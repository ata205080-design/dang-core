import json
import subprocess
import sys
from pathlib import Path

import pytest

from dang.database.migration_baseline import (
    load_baseline_manifest,
    migration_source_inventory,
    missing_baseline_sources,
    reconstructed_candidate_status,
)


def test_canonical_baseline_manifest_matches_the_seven_applied_versions():
    root = Path(__file__).resolve().parents[1]
    manifest = load_baseline_manifest(root)
    assert manifest == (
        ("20261116100312", "dang_initial_private_schema"),
        ("20261116100324", "dang_security_and_fk_index_hardening"),
        ("20261116185828", "dang_auto_create_profile_on_signup"),
        ("20261126150525", "dang_multitenant_core_v1"),
        ("20261126150631", "dang_rls_hardening_and_fk_delete_scope"),
        ("20261126150925", "dang_rls_tenant_scoping_and_rag_v1"),
        ("20261126151030", "dang_rls_policy_performance_and_fk_indexes"),
    )


def test_missing_baseline_sources_are_reported_without_synthesizing_them():
    root = Path(__file__).resolve().parents[1]
    missing = missing_baseline_sources(root)
    assert len(missing) == 7
    assert all(not (root / "supabase/migrations" / f"{version}_{name}.sql").exists() for version, name in missing)


def test_strict_release_gate_fails_when_applied_baseline_sources_are_missing():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "scripts/check_migration_baseline.py", "--strict"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "applied canonical baseline migration sources are missing" in result.stdout


def test_manifest_rejects_duplicate_or_unsorted_versions(tmp_path):
    (tmp_path / "docs/database").mkdir(parents=True)
    payload = {"applied_baseline": [
        {"version": "20261116100312", "name": "first"},
        {"version": "20261116100312", "name": "first"},
    ]}
    (tmp_path / "docs/database/baseline-migrations.json").write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="duplicate"):
        load_baseline_manifest(tmp_path)


def test_manifest_rejects_invalid_version(tmp_path):
    (tmp_path / "docs/database").mkdir(parents=True)
    payload = {"applied_baseline": [{"version": "bad", "name": "first"}]}
    (tmp_path / "docs/database/baseline-migrations.json").write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="14-digit"):
        load_baseline_manifest(tmp_path)


def test_manifest_rejects_non_object_entry(tmp_path):
    (tmp_path / "docs/database").mkdir(parents=True)
    payload = {"applied_baseline": ["not-an-object"]}
    (tmp_path / "docs/database/baseline-migrations.json").write_text(json.dumps(payload))
    with pytest.raises(TypeError, match="entries must be objects"):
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


def test_reconstructed_schema_candidate_cannot_satisfy_historical_baseline(
    tmp_path,
):
    manifest_dir = tmp_path / "docs/database"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "baseline-migrations.json").write_text(
        json.dumps(
            {
                "applied_baseline": [
                    {
                        "version": "20261116100312",
                        "name": "dang_initial_private_schema",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    candidate = migrations / "20261116100312_dang_initial_private_schema.sql"
    candidate.write_text(
        "-- DANG generated schema baseline candidate\n"
        "-- NOT a historical migration and NOT approved for direct production application.\n"
        "CREATE TABLE public.example (id uuid primary key);\n",
        encoding="utf-8",
    )

    assert missing_baseline_sources(tmp_path) == (
        ("20261116100312", "dang_initial_private_schema"),
    )


def test_real_migration_sql_is_not_rejected_by_candidate_guard(tmp_path):
    manifest_dir = tmp_path / "docs/database"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "baseline-migrations.json").write_text(
        json.dumps(
            {
                "applied_baseline": [
                    {
                        "version": "20261116100312",
                        "name": "dang_initial_private_schema",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    source = migrations / "20261116100312_dang_initial_private_schema.sql"
    source.write_text(
        "-- Original migration source\nCREATE SCHEMA IF NOT EXISTS private;\n",
        encoding="utf-8",
    )

    assert missing_baseline_sources(tmp_path) == ()


def test_reconstructed_candidate_is_reported_but_never_counts_as_history(tmp_path):
    candidate = tmp_path / "supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql"
    candidate.parent.mkdir(parents=True)
    candidate.write_text(
        "-- NON-AUTHORITATIVE reconstructed baseline candidate\\n"
        "-- NOT any of the seven historical migrations\\n"
        "-- NOT APPROVED for production application\\n"
        "select 1;\\n",
        encoding="utf-8",
    )
    ok, message = reconstructed_candidate_status(tmp_path)
    assert ok is True
    assert "disposable validation only" in message


def test_reconstructed_candidate_requires_all_provenance_markers(tmp_path):
    candidate = tmp_path / "supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("-- reconstructed candidate\\nselect 1;\\n", encoding="utf-8")
    ok, message = reconstructed_candidate_status(tmp_path)
    assert ok is False
    assert "provenance markers" in message


def test_reconstructed_candidate_is_not_a_historical_migration_source(tmp_path):
    manifest_dir = tmp_path / "docs/database"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "baseline-migrations.json").write_text(
        json.dumps({"applied_baseline": [
            {"version": "20261116100312", "name": "dang_initial_private_schema"}
        ]}),
        encoding="utf-8",
    )
    (tmp_path / "supabase/migrations").mkdir(parents=True)
    candidate = tmp_path / "supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql"
    candidate.parent.mkdir(parents=True)
    candidate.write_text(
        "-- NON-AUTHORITATIVE reconstructed baseline candidate\\n"
        "-- NOT any of the seven historical migrations\\n"
        "-- NOT APPROVED for production application\\nselect 1;\\n",
        encoding="utf-8",
    )
    assert missing_baseline_sources(tmp_path) == (
        ("20261116100312", "dang_initial_private_schema"),
    )
