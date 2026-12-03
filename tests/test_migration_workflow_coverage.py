import sys

from dang.database.migration_workflow_coverage import check_workflow_coverage, main


def _layout(root):
    (root / "supabase/migrations").mkdir(parents=True)
    (root / ".github/workflows").mkdir(parents=True)


def test_all_migrations_must_be_referenced_by_a_workflow(tmp_path):
    _layout(tmp_path)
    (tmp_path / "supabase/migrations/20261201090000_first.sql").write_text("select 1;")
    (tmp_path / "supabase/migrations/20261201100000_second.sql").write_text("select 2;")
    (tmp_path / ".github/workflows/ci.yml").write_text(
        "run: psql -f supabase/migrations/20261201090000_first.sql"
    )

    migrations, missing, stale = check_workflow_coverage(tmp_path)

    assert len(migrations) == 2
    assert missing == ("20261201100000_second.sql",)
    assert stale == ()


def test_stale_workflow_reference_is_rejected(tmp_path):
    _layout(tmp_path)
    (tmp_path / "supabase/migrations/20261201090000_first.sql").write_text("select 1;")
    (tmp_path / ".github/workflows/ci.yml").write_text(
        "run: psql -f supabase/migrations/20261201090000_first.sql\n"
        "run: psql -f supabase/migrations/20261202090000_removed.sql"
    )

    _, missing, stale = check_workflow_coverage(tmp_path)

    assert missing == ()
    assert stale == ("20261202090000_removed.sql",)


def test_coverage_gate_passes_for_complete_references(tmp_path, monkeypatch, capsys):
    _layout(tmp_path)
    (tmp_path / "supabase/migrations/20261201090000_first.sql").write_text("select 1;")
    (tmp_path / ".github/workflows/ci.yaml").write_text(
        "run: psql -f supabase/migrations/20261201090000_first.sql"
    )
    monkeypatch.setattr(
        sys, "argv",
        ["check_migration_workflow_coverage.py", "--repo-root", str(tmp_path)],
    )

    assert main() == 0
    assert "every active SQL migration is referenced" in capsys.readouterr().out


def test_malformed_migration_filename_fails_closed(tmp_path):
    _layout(tmp_path)
    (tmp_path / "supabase/migrations/not-a-migration.sql").write_text("select 1;")

    try:
        check_workflow_coverage(tmp_path)
    except ValueError as exc:
        assert "Malformed SQL migration filename" in str(exc)
    else:
        raise AssertionError("malformed migration filename was accepted")
