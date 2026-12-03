from __future__ import annotations

import json

from dang.database.migration_baseline import deployment_baseline_source_error


def _repo(tmp_path, *, path="supabase/bootstrap/baseline.sql", source=True):
    (tmp_path / "docs/database").mkdir(parents=True)
    (tmp_path / "supabase/migrations").mkdir(parents=True)
    manifest = {
        "legacy_applied_history": [],
        "active_baseline": [],
        "deployment_baseline": {"status": "ready", "path": path},
    }
    (tmp_path / "docs/database/baseline-migrations.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    if source:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("-- reviewed bootstrap artifact\nselect 1;\n", encoding="utf-8")
    return manifest


def test_deployment_baseline_artifact_is_validated_outside_feature_migrations(tmp_path):
    manifest = _repo(tmp_path)
    assert deployment_baseline_source_error(tmp_path, manifest) is None


def test_deployment_baseline_rejects_missing_artifact(tmp_path):
    manifest = _repo(tmp_path, source=False)
    assert "missing, empty, or non-authoritative" in deployment_baseline_source_error(
        tmp_path, manifest
    )


def test_deployment_baseline_rejects_feature_migrations_directory(tmp_path):
    manifest = _repo(tmp_path, path="supabase/migrations/20261203120000_baseline.sql")
    assert "outside supabase/migrations" in deployment_baseline_source_error(
        tmp_path, manifest
    )


def test_deployment_baseline_rejects_repository_path_traversal(tmp_path):
    manifest = _repo(tmp_path, path="../outside.sql", source=False)
    assert "inside the repository" in deployment_baseline_source_error(tmp_path, manifest)


def test_deployment_baseline_rejects_reconstructed_non_authoritative_candidate(tmp_path):
    manifest = _repo(tmp_path, path="supabase/bootstrap/baseline.sql")
    (tmp_path / "supabase/bootstrap/baseline.sql").write_text(
        "-- NON-AUTHORITATIVE disposable only\nselect 1;\n", encoding="utf-8"
    )
    assert "non-authoritative" in deployment_baseline_source_error(tmp_path, manifest)
