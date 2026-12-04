from __future__ import annotations

from pathlib import Path
from runpy import run_path

_AUDIT = run_path(str(Path(__file__).resolve().parents[1] / "scripts/audit_clean_install_dependencies.py"))
build_inventory = _AUDIT["build_inventory"]
scan_migration = _AUDIT["scan_migration"]


def test_scan_migration_finds_core_relations_functions_extensions_and_roles(tmp_path):
    sql = """
    -- CREATE TABLE public.comment_only (id uuid);
    CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;
    CREATE TABLE public.organizations (id uuid primary key);
    CREATE TABLE public.organization_members (
        user_id uuid REFERENCES auth.users(id),
        organization_id uuid REFERENCES public.organizations(id)
    );
    ALTER TABLE public.organization_members ENABLE ROW LEVEL SECURITY;
    CREATE INDEX members_org_idx ON public.organization_members (organization_id);
    CREATE FUNCTION private.is_member(uuid) RETURNS boolean LANGUAGE sql AS $$
        SELECT true;
    $$;
    SELECT private.is_member('00000000-0000-0000-0000-000000000000');
    GRANT SELECT ON TABLE public.organization_members TO authenticated;
    GRANT EXECUTE ON FUNCTION private.is_member(uuid) TO service_role;
    """
    entry = scan_migration(tmp_path / "20261203100000_example.sql", sql)

    assert "public.organizations" in entry["relations"]
    assert "public.organization_members" in entry["relations"]
    assert "auth.users" in entry["relations"]
    assert "private.is_member" in entry["defined_functions"]
    assert "private.is_member" in entry["qualified_call_references"]
    assert "vector" in entry["extensions"]
    assert "authenticated" in entry["roles"]
    assert "service_role" in entry["roles"]
    assert "auth.users" in entry["special_references"]
    assert entry["auth_uid_call_count"] == 0
    assert entry["auth_users_reference_count"] == 1


def test_scan_migration_counts_auth_uid_calls_but_ignores_comments(tmp_path):
    entry = scan_migration(
        tmp_path / "20261203100000_example.sql",
        """
        -- SELECT auth.uid();
        CREATE POLICY own_rows ON public.items
            FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));
        SELECT auth.uid();
        """,
    )

    assert entry["auth_uid_call_count"] == 2
    assert entry["auth_users_reference_count"] == 0


def test_scan_migration_does_not_promote_unqualified_sql_functions_to_tables(tmp_path):
    entry = scan_migration(
        tmp_path / "20261203100000_example.sql",
        """
        SELECT * FROM public.organization_members;
        SELECT * FROM jsonb_array_elements('[1, 2]'::jsonb);
        """,
    )
    assert "public.organization_members" in entry["relations"]
    assert "public.jsonb_array_elements" not in entry["relations"]


def test_scan_migration_ignores_comment_only_relation_references(tmp_path):
    entry = scan_migration(
        tmp_path / "20261203100000_example.sql",
        "-- CREATE TABLE public.fake_table (id uuid);\nSELECT 1;\n",
    )
    assert entry["relations"] == []


def test_build_inventory_is_timestamp_ordered_and_aggregates_sources(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "20261203110000_second.sql").write_text(
        "ALTER TABLE public.organizations ADD COLUMN name text;", encoding="utf-8"
    )
    (migrations / "20261203100000_first.sql").write_text(
        "CREATE TABLE public.organizations (id uuid REFERENCES auth.users(id));", encoding="utf-8"
    )

    inventory = build_inventory(tmp_path)

    assert inventory["migration_count"] == 2
    assert [entry["migration"] for entry in inventory["migrations"]] == [
        "20261203100000_first.sql",
        "20261203110000_second.sql",
    ]
    assert inventory["relations"]["public.organizations"] == [
        "20261203100000_first.sql",
        "20261203110000_second.sql",
    ]
    assert inventory["created_tables"]["public.organizations"] == [
        "20261203100000_first.sql"
    ]
    assert "public.organizations" not in inventory["baseline_prerequisite_candidates"]
    assert "auth.users" in inventory["platform_managed_relation_references"]
    assert "auth.users" not in inventory["baseline_prerequisite_candidates"]


def test_build_inventory_rejects_malformed_sql_migration_filename(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "not-a-migration.sql").write_text("SELECT 1;", encoding="utf-8")

    try:
        build_inventory(tmp_path)
    except ValueError as exc:
        assert "Malformed migration filenames" in str(exc)
    else:
        raise AssertionError("Malformed migration filename was accepted")


def test_build_inventory_separates_platform_managed_from_application_prerequisites(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "20261203100000_example.sql").write_text(
        """
        ALTER TABLE public.organizations ADD COLUMN display_name text;
        CREATE TABLE public.approval_requests (
            id uuid primary key,
            organization_id uuid REFERENCES public.organizations(id),
            requester_id uuid REFERENCES auth.users(id)
        );
        """,
        encoding="utf-8",
    )

    inventory = build_inventory(tmp_path)

    assert inventory["baseline_prerequisite_candidates"] == ["public.organizations"]
    assert inventory["platform_managed_relation_references"] == ["auth.users"]
    assert inventory["baseline_prerequisite_sources"]["public.organizations"] == [
        "20261203100000_example.sql"
    ]


def test_scan_migration_inventories_sql_objects_and_security_controls(tmp_path):
    sql = """
    CREATE TYPE public.job_state AS ENUM ('queued', 'done');
    CREATE SEQUENCE public.job_sequence;
    CREATE VIEW public.active_jobs AS SELECT id FROM public.jobs;
    CREATE INDEX jobs_id_idx ON public.jobs (id);
    CREATE TRIGGER jobs_touch BEFORE UPDATE ON public.jobs
        FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();
    CREATE POLICY jobs_read ON public.jobs FOR SELECT TO authenticated USING (true);
    ALTER TABLE public.jobs ENABLE ROW LEVEL SECURITY;
    GRANT SELECT ON TABLE public.jobs TO authenticated;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO authenticated;
    CREATE FUNCTION private.can_read_job(uuid) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        SELECT true;
    $$;
    """
    entry = scan_migration(tmp_path / "20261203100000_example.sql", sql)

    assert "public.job_state" in entry["created_types"]
    assert "public.job_sequence" in entry["created_sequences"]
    assert "public.active_jobs" in entry["created_views"]
    assert "public.jobs" in entry["index_targets"]
    assert "public.jobs" in entry["trigger_targets"]
    assert "public.jobs" in entry["policy_targets"]
    assert "public.jobs" in entry["rls_targets"]
    assert entry["grant_statement_count"] == 2
    assert entry["default_privilege_statement_count"] == 1
    assert entry["security_definer_marker_count"] == 1
    assert entry["search_path_marker_count"] == 1


def test_build_inventory_identifies_undefined_application_function_prerequisites(tmp_path):
    migrations = tmp_path / "supabase/migrations"
    migrations.mkdir(parents=True)
    (migrations / "20261203100000_example.sql").write_text(
        """
        CREATE TABLE public.agent_runs (
            organization_id uuid REFERENCES public.organizations(id)
        );
        CREATE FUNCTION private.is_org_member(uuid) RETURNS boolean
            LANGUAGE sql AS $ SELECT true $;
        SELECT private.has_org_role('00000000-0000-0000-0000-000000000000', ARRAY['owner']);
        SELECT auth.uid();
        SELECT extensions.gen_random_uuid();
        """,
        encoding="utf-8",
    )

    inventory = build_inventory(tmp_path)

    assert "private.has_org_role" in inventory["baseline_function_prerequisite_candidates"]
    assert "public.organizations" not in inventory["baseline_function_prerequisite_candidates"]
    assert "private.is_org_member" not in inventory["baseline_function_prerequisite_candidates"]
    assert "auth.uid" not in inventory["baseline_function_prerequisite_candidates"]
    assert "extensions.gen_random_uuid" not in inventory["baseline_function_prerequisite_candidates"]
