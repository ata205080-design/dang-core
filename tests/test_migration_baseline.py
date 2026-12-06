import json
import sys

from dang.database.migration_baseline import main


def _write_manifest(
    repo_root, entries, project_ref=None, source_provenance=None, replay_verified=None
):
    manifest = repo_root / "docs" / "database" / "baseline-migrations.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    payload = {"project_ref": project_ref, "applied_baseline": entries}
    if source_provenance is not None:
        payload["source_provenance"] = source_provenance
    if replay_verified is not None:
        payload["replay_verified"] = replay_verified
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    (repo_root / "supabase" / "migrations").mkdir(parents=True, exist_ok=True)


def test_strict_baseline_gate_fails_when_applied_source_is_missing(
    tmp_path, monkeypatch, capsys
):
    _write_manifest(
        tmp_path,
        [{"version": "20261116100312", "name": "dang_initial_private_schema"}],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)],
    )

    assert main() == 1
    assert "applied canonical baseline migration sources are missing" in capsys.readouterr().out


def test_non_strict_baseline_check_reports_missing_source_without_failing(
    tmp_path, monkeypatch, capsys
):
    _write_manifest(
        tmp_path,
        [{"version": "20261116100312", "name": "dang_initial_private_schema"}],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_migration_baseline.py", "--repo-root", str(tmp_path)],
    )

    assert main() == 0
    assert "applied canonical baseline migration sources are missing" in capsys.readouterr().out


def test_strict_baseline_gate_rejects_manifest_for_another_supabase_project(
    tmp_path, monkeypatch, capsys
):
    _write_manifest(
        tmp_path,
        [{"version": "20261116100312", "name": "dang_initial_private_schema"}],
        project_ref="xxcofgrqofonjqrckkze",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "check_migration_baseline.py",
            "--strict",
            "--expected-project-ref",
            "iljeopryjyrngdyzifgz",
            "--repo-root",
            str(tmp_path),
        ],
    )

    assert main() == 1
    assert "does not match expected target" in capsys.readouterr().out


def test_non_strict_baseline_report_surfaces_project_target_mismatch(
    tmp_path, monkeypatch, capsys
):
    _write_manifest(
        tmp_path,
        [{"version": "20261116100312", "name": "dang_initial_private_schema"}],
        project_ref="xxcofgrqofonjqrckkze",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "check_migration_baseline.py",
            "--expected-project-ref",
            "iljeopryjyrngdyzifgz",
            "--repo-root",
            str(tmp_path),
        ],
    )

    assert main() == 0
    assert "does not match expected target" in capsys.readouterr().out

def test_strict_baseline_gate_rejects_empty_placeholder_source(
    tmp_path, monkeypatch, capsys
):
    _write_manifest(
        tmp_path,
        [{"version": "20261116100312", "name": "dang_initial_private_schema"}],
    )
    placeholder = (
        tmp_path / "supabase" / "migrations"
        / "20261116100312_dang_initial_private_schema.sql"
    )
    placeholder.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)],
    )

    assert main() == 1
    assert "applied canonical baseline migration sources are missing" in capsys.readouterr().out



def test_strict_gate_blocks_reconstructed_sources_until_clean_replay(
    tmp_path, monkeypatch, capsys
):
    entries = [
        {"version": "20261116100312", "name": "dang_initial_private_schema"}
    ]
    _write_manifest(
        tmp_path,
        entries,
        source_provenance="reconstructed_from_live_schema",
        replay_verified=False,
    )
    source = (
        tmp_path / "supabase" / "migrations"
        / "20261116100312_dang_initial_private_schema.sql"
    )
    source.write_text("-- DANG BASELINE RECONSTRUCTION\nselect 1;\n", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)],
    )

    assert main() == 1
    assert "have not yet passed the clean PostgreSQL replay gate" in capsys.readouterr().out


def test_strict_gate_accepts_reconstructed_sources_after_clean_replay(
    tmp_path, monkeypatch, capsys
):
    entries = [
        {"version": "20261116100312", "name": "dang_initial_private_schema"}
    ]
    _write_manifest(
        tmp_path,
        entries,
        source_provenance="reconstructed_from_live_schema",
        replay_verified=True,
    )
    source = (
        tmp_path / "supabase" / "migrations"
        / "20261116100312_dang_initial_private_schema.sql"
    )
    source.write_text("-- DANG BASELINE RECONSTRUCTION\nselect 1;\n", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)],
    )

    assert main() == 0
    assert "clean replay is recorded as passing" in capsys.readouterr().out
