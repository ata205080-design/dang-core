# ruff: noqa: I001
import json
import sys


LEGACY = [{"version": "20261116100312", "name": "dang_initial_private_schema"}]


def _write_manifest(repo_root, *, active=None, deployment_status="not_ready"):
    manifest = repo_root / "docs" / "database" / "baseline-migrations.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "legacy_applied_history": LEGACY,
                "active_baseline": active or [],
                "deployment_baseline": {
                    "status": deployment_status,
                    "path": (
                        "supabase/baseline/new-baseline.sql"
                        if deployment_status == "ready"
                        else None
                    ),
                },
            }
        ),
        encoding="utf-8",
    )
    (repo_root / "supabase" / "migrations").mkdir(parents=True, exist_ok=True)


def _write_baseline_sql(
    repo_root, *, include_default_acls=True, include_global_public_acl=True,
    exclude_tables=None, extra=""
):
    tables = (
        "agent_runs",
        "agents",
        "audit_events",
        "conversations",
        "departments",
        "knowledge_chunks",
        "knowledge_documents",
        "messages",
        "organization_members",
        "organizations",
        "profiles",
        "tool_registry",
        "user_settings",
        "workflow_registry",
    )
    excluded = set(exclude_tables or ())
    statements = [
        'CREATE EXTENSION IF NOT EXISTS "pgcrypto" WITH SCHEMA "extensions";',
        'CREATE EXTENSION IF NOT EXISTS "vector" WITH SCHEMA "extensions";',
        "CREATE SCHEMA IF NOT EXISTS private;",
        "CREATE FUNCTION private.has_org_role(p_org_id uuid, p_roles text[]) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO 'pg_catalog', 'public' AS $function$ SELECT EXISTS (SELECT 1 FROM public.organization_members m WHERE m.organization_id = p_org_id AND m.user_id = (SELECT auth.uid()) AND m.status = 'active' AND m.role = ANY(p_roles)) $function$;",
        "CREATE FUNCTION private.is_org_member(p_org_id uuid) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO 'pg_catalog', 'public' AS $function$ SELECT EXISTS (SELECT 1 FROM public.organization_members m WHERE m.organization_id = p_org_id AND m.user_id = (SELECT auth.uid()) AND m.status = 'active') $function$;",
        "REVOKE ALL ON SCHEMA private FROM PUBLIC, anon, service_role;",
        "GRANT USAGE ON SCHEMA private TO authenticated;",
        "REVOKE ALL ON FUNCTION private.has_org_role(uuid, text[]) FROM PUBLIC, anon, service_role;",
        "REVOKE ALL ON FUNCTION private.is_org_member(uuid) FROM PUBLIC, anon, service_role;",
        "GRANT EXECUTE ON FUNCTION private.has_org_role(uuid, text[]) TO authenticated;",
        "GRANT EXECUTE ON FUNCTION private.is_org_member(uuid) TO authenticated;",
    ]
    for table in tables:
        if table not in excluded:
            statements.append(f"CREATE TABLE public.{table} (id uuid primary key);")
            statements.append(
                f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;"
            )
    if include_default_acls:
        statements.extend(
            [
                (
                    "ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public "
                    "REVOKE ALL ON TABLES FROM anon, authenticated, service_role;"
                ),
                (
                    "ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public "
                    "REVOKE EXECUTE ON FUNCTIONS FROM anon, authenticated, service_role;"
                ),
                (
                    "ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public "
                    "REVOKE ALL ON SEQUENCES FROM anon, authenticated, service_role;"
                ),
            ]
        )
    if include_global_public_acl:
        statements.append(
            "ALTER DEFAULT PRIVILEGES FOR ROLE postgres REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;"
        )
    if extra:
        statements.append(extra)
    baseline = repo_root / "supabase" / "baseline" / "new-baseline.sql"
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text("\n".join(statements), encoding="utf-8")
    return baseline


def test_legacy_history_does_not_block_active_development(tmp_path, monkeypatch, capsys):
    from dang.database.migration_baseline import main

    _write_manifest(tmp_path)
    monkeypatch.setattr(sys, "argv", ["check_migration_baseline.py", "--repo-root", str(tmp_path)])

    assert main() == 0
    output = capsys.readouterr().out
    assert "audit-only and excluded from active checks" in output
    assert "NOT READY" in output
    assert "applied canonical baseline migration sources are missing" not in output


def test_strict_gate_still_blocks_until_new_deployment_baseline_is_ready(
    tmp_path, monkeypatch, capsys
):
    from dang.database.migration_baseline import main

    _write_manifest(tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 1
    assert "new authoritative deployment baseline has not been approved" in capsys.readouterr().out


def test_strict_gate_rejects_missing_active_baseline_source(tmp_path, monkeypatch, capsys):
    from dang.database.migration_baseline import main

    _write_manifest(
        tmp_path,
        active=[{"version": "20261202100000", "name": "dang_new_baseline"}],
        deployment_status="ready",
    )
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 1
    assert "active baseline source files are missing" in capsys.readouterr().out


def test_strict_gate_rejects_empty_active_placeholder(tmp_path, monkeypatch, capsys):
    from dang.database.migration_baseline import main

    _write_manifest(
        tmp_path,
        active=[{"version": "20261202100000", "name": "dang_new_baseline"}],
        deployment_status="ready",
    )
    placeholder = tmp_path / "supabase" / "migrations" / "20261202100000_dang_new_baseline.sql"
    placeholder.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 1
    assert "active baseline source files are missing" in capsys.readouterr().out


def test_strict_gate_rejects_ready_baseline_without_default_acl_contract(
    tmp_path, monkeypatch, capsys
):
    from dang.database.migration_baseline import main

    _write_manifest(tmp_path, deployment_status="ready")
    _write_baseline_sql(tmp_path, include_default_acls=False)
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 1
    assert "least-privilege default ACL revokes" in capsys.readouterr().out


def test_strict_gate_accepts_explicit_least_privilege_default_acl_contract(
    tmp_path, monkeypatch, capsys
):
    from dang.database.migration_baseline import main

    _write_manifest(tmp_path, deployment_status="ready")
    _write_baseline_sql(tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 0
    assert "Verified: separate deployment baseline artifact" in capsys.readouterr().out



def test_baseline_gate_rejects_private_helper_without_active_membership_semantics(tmp_path):
    from dang.database.migration_baseline import deployment_baseline_content_contract_error

    _write_manifest(tmp_path, deployment_status="ready")
    baseline = _write_baseline_sql(tmp_path)
    sql = baseline.read_text(encoding="utf-8").replace(
        "AND m.status = 'active' AND m.role = ANY(p_roles)",
        "AND m.status = 'pending' AND m.role = ANY(p_roles)",
    )
    baseline.write_text(sql, encoding="utf-8")
    manifest = {
        "deployment_baseline": {
            "status": "ready",
            "path": "supabase/baseline/new-baseline.sql",
        }
    }

    assert "missing safe private helper definitions" in deployment_baseline_content_contract_error(
        tmp_path, manifest
    )



def test_baseline_gate_rejects_private_helper_without_explicit_public_execute_revoke(tmp_path):
    from dang.database.migration_baseline import deployment_baseline_content_contract_error

    _write_manifest(tmp_path, deployment_status="ready")
    baseline = _write_baseline_sql(tmp_path)
    sql = baseline.read_text(encoding="utf-8").replace(
        "REVOKE ALL ON FUNCTION private.has_org_role(uuid, text[]) FROM PUBLIC, anon, service_role;",
        "",
    )
    baseline.write_text(sql, encoding="utf-8")
    manifest = {
        "deployment_baseline": {
            "status": "ready",
            "path": "supabase/baseline/new-baseline.sql",
        }
    }

    assert "explicit EXECUTE revokes for private.has_org_role" in (
        deployment_baseline_content_contract_error(tmp_path, manifest)
    )

def test_baseline_gate_rejects_private_helper_without_authenticated_grant(tmp_path):
    from dang.database.migration_baseline import deployment_baseline_content_contract_error

    _write_manifest(tmp_path, deployment_status="ready")
    baseline = _write_baseline_sql(tmp_path)
    sql = baseline.read_text(encoding="utf-8").replace(
        "GRANT EXECUTE ON FUNCTION private.is_org_member(uuid) TO authenticated;",
        "REVOKE EXECUTE ON FUNCTION private.is_org_member(uuid) FROM authenticated;",
    )
    baseline.write_text(sql, encoding="utf-8")
    manifest = {
        "deployment_baseline": {
            "status": "ready",
            "path": "supabase/baseline/new-baseline.sql",
        }
    }

    assert "missing authenticated EXECUTE grants" in deployment_baseline_content_contract_error(
        tmp_path, manifest
    )

def test_default_acl_contract_in_comments_does_not_satisfy_gate(tmp_path):
    from dang.database.migration_baseline import deployment_baseline_content_contract_error

    _write_manifest(tmp_path, deployment_status="ready")
    _write_baseline_sql(
        tmp_path,
        include_default_acls=False,
        extra=(
            "-- ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public\\n"
            "-- REVOKE ALL ON TABLES FROM anon, authenticated, service_role;\\n"
            "-- ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public\\n"
            "-- REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon, authenticated, service_role;\\n"
            "-- ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public\\n"
            "-- REVOKE ALL ON SEQUENCES FROM anon, authenticated, service_role;"
        ),
    )
    manifest = {
        "deployment_baseline": {
            "status": "ready",
            "path": "supabase/baseline/new-baseline.sql",
        }
    }

    assert "least-privilege default ACL revokes" in deployment_baseline_content_contract_error(
        tmp_path, manifest
    )


def test_strict_gate_rejects_baseline_missing_a_canonical_core_table(
    tmp_path, monkeypatch, capsys
):
    from dang.database.migration_baseline import main

    _write_manifest(tmp_path, deployment_status="ready")
    _write_baseline_sql(tmp_path, exclude_tables={"workflow_registry"})
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 1
    output = capsys.readouterr().out
    assert "missing public tables: workflow_registry" in output


def test_strict_gate_rejects_schema_scoped_function_revoke_without_global_public_revoke(
    tmp_path, monkeypatch, capsys
):
    from dang.database.migration_baseline import main

    _write_manifest(tmp_path, deployment_status="ready")
    _write_baseline_sql(tmp_path, include_global_public_acl=False)
    monkeypatch.setattr(
        sys, "argv", ["check_migration_baseline.py", "--strict", "--repo-root", str(tmp_path)]
    )

    assert main() == 1
    assert "global_functions" in capsys.readouterr().out
