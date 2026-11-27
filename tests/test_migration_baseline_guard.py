import json
from pathlib import Path

import pytest

from dang.database.migration_baseline import (
    load_baseline_manifest,
    missing_baseline_sources,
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
