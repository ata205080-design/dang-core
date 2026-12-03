from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

_MIGRATION_FILENAME = re.compile(r"(?P<version>[0-9]{14})_(?P<name>[a-z0-9_]+)\.sql\Z")
_ENTRY_VERSION = re.compile(r"[0-9]{14}\Z")
_ENTRY_NAME = re.compile(r"[a-z0-9_]+\Z")


def _parse_entries(entries: object, field: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(entries, list):
        raise TypeError(f"Baseline manifest field {field!r} must be a list")
    parsed: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise TypeError(f"Baseline manifest entries in {field!r} must be objects")
        version, name = entry.get("version"), entry.get("name")
        if not isinstance(version, str) or not _ENTRY_VERSION.fullmatch(version):
            raise ValueError("Baseline migration version must be a 14-digit timestamp")
        if not isinstance(name, str) or not _ENTRY_NAME.fullmatch(name):
            raise ValueError("Baseline migration name must be a lowercase identifier")
        parsed.append((version, name))
    if len(parsed) != len(set(parsed)):
        raise ValueError(f"Baseline manifest field {field!r} contains duplicate entries")
    if parsed != sorted(parsed):
        raise ValueError(f"Baseline manifest field {field!r} must be timestamp ordered")
    return tuple(parsed)


def load_baseline_manifest(repo_root: Path) -> dict:
    manifest_path = repo_root / "docs/database/baseline-migrations.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("Baseline migration manifest must be a JSON object")
    legacy = _parse_entries(payload.get("legacy_applied_history"), "legacy_applied_history")
    active = _parse_entries(payload.get("active_baseline"), "active_baseline")
    if set(legacy) & set(active):
        raise ValueError("Legacy audit history must not overlap the active baseline")
    deployment = payload.get("deployment_baseline")
    if not isinstance(deployment, dict) or deployment.get("status") not in {"not_ready", "ready"}:
        raise ValueError("deployment_baseline must declare status 'not_ready' or 'ready'")
    if deployment["status"] == "ready" and not deployment.get("path"):
        raise ValueError("A ready deployment baseline must declare its source path")
    return payload


_NON_AUTHORITATIVE_SOURCE_MARKERS = (
    "generated schema baseline candidate",
    "not a historical migration",
    "not approved for direct production application",
    "non-authoritative",
    "disposable only",
)


def _has_tracked_source(path: Path) -> bool:
    """Reject empty placeholders and explicitly reconstructed schema candidates."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        with path.open("r", encoding="utf-8") as source:
            header = "".join(source.readline() for _ in range(20)).lower()
    except (OSError, UnicodeDecodeError):
        return False
    return not any(marker in header for marker in _NON_AUTHORITATIVE_SOURCE_MARKERS)


_RECONSTRUCTED_CANDIDATE = "supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql"
_RECONSTRUCTED_MARKERS = (
    "non-authoritative",
    "not any of the seven historical migrations",
    "not approved for production application",
)


def reconstructed_candidate_status(repo_root: Path) -> tuple[bool, str]:
    """Report availability of a disposable candidate without treating it as history."""
    path = repo_root / _RECONSTRUCTED_CANDIDATE
    if not path.is_file() or path.stat().st_size == 0:
        return False, f"missing disposable reconstructed candidate: {_RECONSTRUCTED_CANDIDATE}"
    try:
        with path.open("r", encoding="utf-8") as source:
            header = "".join(source.readline() for _ in range(12)).lower()
    except (OSError, UnicodeDecodeError):
        return False, f"unreadable disposable reconstructed candidate: {_RECONSTRUCTED_CANDIDATE}"
    if not all(marker in header for marker in _RECONSTRUCTED_MARKERS):
        return False, "reconstructed candidate provenance markers are incomplete"
    return True, f"available for disposable validation only: {_RECONSTRUCTED_CANDIDATE}"


def missing_active_baseline_sources(repo_root: Path) -> tuple[tuple[str, str], ...]:
    manifest = load_baseline_manifest(repo_root)
    migrations_dir = repo_root / "supabase/migrations"
    return tuple(
        (version, name)
        for version, name in _parse_entries(manifest["active_baseline"], "active_baseline")
        if not _has_tracked_source(migrations_dir / f"{version}_{name}.sql")
    )



def deployment_baseline_source_error(repo_root: Path, manifest: dict) -> str | None:
    """Validate the separate bootstrap artifact; it must never enter feature migrations."""
    deployment = manifest["deployment_baseline"]
    if deployment["status"] != "ready":
        return None
    raw_path = deployment.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return "ready deployment baseline must declare a relative source path"
    relative = Path(raw_path)
    if relative.is_absolute() or ".." in relative.parts:
        return "deployment baseline path must stay inside the repository"
    migrations_root = Path("supabase/migrations")
    if relative == migrations_root or migrations_root in relative.parents:
        return "deployment baseline must remain outside supabase/migrations"
    root = repo_root.resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root):
        return "deployment baseline path resolves outside the repository"
    if not _has_tracked_source(candidate):
        return f"deployment baseline source is missing, empty, or non-authoritative: {raw_path}"
    return None


def deployment_baseline_content_contract_error(
    repo_root: Path,
    manifest: dict,
    *,
    allow_non_authoritative_candidate: bool = False,
) -> str | None:
    """Require core tables, RLS, extensions and least-privilege default ACLs.

    The candidate-only opt-in validates SQL contents without approving the
    artifact as the authoritative deployment baseline.
    """
    deployment = manifest["deployment_baseline"]
    if deployment["status"] != "ready":
        return None
    source_error = deployment_baseline_source_error(repo_root, manifest)
    if source_error and not (
        allow_non_authoritative_candidate
        and source_error.startswith(
            "deployment baseline source is missing, empty, or non-authoritative:"
        )
    ):
        return source_error
    raw_path = deployment.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return "ready deployment baseline must declare a relative source path"
    path = (repo_root / raw_path).resolve()
    if not path.is_file():
        return f"deployment baseline source is missing: {raw_path}"
    try:
        sql = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return f"deployment baseline source is unreadable: {raw_path}"

    # Remove comments so documentation cannot satisfy the executable ACL contract.
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    sql = re.sub(r"(?m)--[^\n]*", "", sql)
    normalized = re.sub(r"\s+", " ", sql).lower()
    required_tables = (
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
    missing_tables = [
        table
        for table in required_tables
        if not re.search(
            rf"\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?"
            rf'(?:"?public"?\s*\.\s*)?"?{re.escape(table)}"?\s*\(',
            normalized,
        )
    ]
    missing_rls = [
        table
        for table in required_tables
        if not re.search(
            rf"\balter\s+table\s+(?:if\s+exists\s+)?"
            rf'(?:"?public"?\s*\.\s*)?"?{re.escape(table)}"?'
            rf"\s+enable\s+row\s+level\s+security\b",
            normalized,
        )
    ]
    missing_extensions = [
        extension
        for extension in ("pgcrypto", "vector")
        if not re.search(
            rf"\bcreate\s+extension\s+(?:if\s+not\s+exists\s+)?"
            rf"""["']?{extension}["']?(?=\s|;|$)""",
            normalized,
        )
    ]
    if missing_tables or missing_rls or missing_extensions:
        problems = []
        if missing_tables:
            problems.append("missing public tables: " + ", ".join(missing_tables))
        if missing_rls:
            problems.append("missing RLS enablement: " + ", ".join(missing_rls))
        if missing_extensions:
            problems.append("missing required extensions: " + ", ".join(missing_extensions))
        return "deployment baseline schema contract incomplete; " + "; ".join(problems)

    if not re.search(r"\bcreate\s+schema\s+(?:if\s+not\s+exists\s+)?private\b", normalized):
        return "deployment baseline schema contract incomplete; missing private schema"

    helper_names = ("has_org_role", "is_org_member")
    helper_positions: dict[str, int] = {}
    unsafe_helpers: list[str] = []
    missing_helper_grants: list[str] = []
    for helper in helper_names:
        helper_pattern = re.compile(
            rf"\bcreate\s+(?:or\s+replace\s+)?function\s+"
            rf"private\.{helper}\s*\((?P<args>.*?)\)\s*returns\s+boolean\b"
            rf"(?P<declaration>.*?)"
            rf"(?P<tag>\$[a-z0-9_]*\$)(?P<body>.*?)(?P=tag)",
            re.DOTALL,
        )
        match = helper_pattern.search(normalized)
        if match is None:
            unsafe_helpers.append(helper)
            continue
        helper_positions[helper] = match.start()
        declaration = match.group("declaration")
        body = match.group("body")
        safe_declaration = (
            re.search(r"\bsecurity\s+definer\b", declaration)
            and re.search(
                r"\bset\s+search_path\s+(?:to|=)\s*'pg_catalog'\s*,\s*'public'",
                declaration,
            )
        )
        common_body_contract = (
            re.search(r"\bselect\s+exists\s*\(", body)
            and re.search(r"\bfrom\s+public\.organization_members\s+m\b", body)
            and re.search(r"\bm\.organization_id\s*=\s*p_org_id\b", body)
            and re.search(r"\bm\.user_id\s*=\s*\(?\s*select\s+auth\.uid\s*\(\s*\)\s*\)?", body)
            and re.search(r"\bm\.status\s*=\s*'active'(?![a-z0-9_])", body)
        )
        role_body_contract = helper != "has_org_role" or re.search(
            r"\bm\.role\s*=\s*any\s*\(\s*p_roles\s*\)", body
        )
        if not safe_declaration or not common_body_contract or not role_body_contract:
            unsafe_helpers.append(helper)
        if helper == "has_org_role":
            grant_pattern = (
                r"\bgrant\s+execute\s+on\s+function\s+"
                r"private\.has_org_role\s*\(\s*uuid\s*,\s*text\[\]\s*\)"
                r"\s+to\s+authenticated\b"
            )
        else:
            grant_pattern = (
                r"\bgrant\s+execute\s+on\s+function\s+"
                r"private\.is_org_member\s*\(\s*uuid\s*\)"
                r"\s+to\s+authenticated\b"
            )
        if not re.search(grant_pattern, normalized):
            missing_helper_grants.append(helper)
    if unsafe_helpers:
        return (
            "deployment baseline is missing safe private helper definitions: "
            + ", ".join(unsafe_helpers)
        )
    if missing_helper_grants:
        return (
            "deployment baseline is missing authenticated EXECUTE grants for private helpers: "
            + ", ".join(missing_helper_grants)
        )
    if not re.search(
        r"\brevoke\s+all\s+on\s+schema\s+private\s+from\s+[^;]*"
        r"\bpublic\b[^;]*\banon\b[^;]*\bservice_role\b[^;]*;",
        normalized,
    ) or not re.search(
        r"\bgrant\s+usage\s+on\s+schema\s+private\s+to\s+authenticated\b",
        normalized,
    ):
        return "deployment baseline is missing least-privilege private schema grants"

    for helper, signature in (
        ("has_org_role", r"uuid\s*,\s*text\[\]"),
        ("is_org_member", r"uuid"),
    ):
        revoke_pattern = (
            rf"\brevoke\s+(?:all|execute)\s+on\s+function\s+"
            rf"private\.{helper}\s*\(\s*{signature}\s*\)"
            rf"\s+from\s+[^;]*\bpublic\b[^;]*\banon\b[^;]*\bservice_role\b[^;]*;"
        )
        if not re.search(revoke_pattern, normalized):
            return (
                "deployment baseline is missing explicit EXECUTE revokes "
                f"for private.{helper}"
            )
    first_policy = normalized.find("create policy")
    if first_policy >= 0 and any(position > first_policy for position in helper_positions.values()):
        return "private membership helpers must be created before RLS policies that depend on them"

    required = {
        "tables": re.compile(
            r"alter default privileges for role postgres in schema public "
            r"revoke all on tables from [^;]*\banon\b[^;]*\bauthenticated\b[^;]*\bservice_role\b[^;]*;"
        ),
        "functions": re.compile(
            r"alter default privileges for role postgres in schema public "
            r"revoke execute on functions from [^;]*\banon\b[^;]*\bauthenticated\b[^;]*\bservice_role\b[^;]*;"
        ),
        "global_functions": re.compile(
            r"alter default privileges for role postgres "
            r"revoke execute on functions from \bpublic\b[^;]*;"
        ),
        "sequences": re.compile(
            r"alter default privileges for role postgres in schema public "
            r"revoke all on sequences from [^;]*\banon\b[^;]*\bauthenticated\b[^;]*\bservice_role\b[^;]*;"
        ),
    }
    missing = [object_type for object_type, pattern in required.items() if not pattern.search(normalized)]
    if missing:
        return (
            "deployment baseline is missing explicit least-privilege default ACL revokes "
            "for: " + ", ".join(missing)
        )
    return None


def migration_source_inventory(repo_root: Path) -> tuple[tuple[str, str], ...]:
    """Return timestamp-ordered active SQL sources, rejecting ambiguous filenames."""
    migrations_dir = repo_root / "supabase/migrations"
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"Migration directory does not exist: {migrations_dir}")
    parsed: list[tuple[str, str]] = []
    malformed: list[str] = []
    for path in migrations_dir.glob("*.sql"):
        match = _MIGRATION_FILENAME.fullmatch(path.name)
        if match is None:
            malformed.append(path.name)
            continue
        parsed.append((match.group("version"), match.group("name")))
    if malformed:
        raise ValueError("Malformed SQL migration filenames: " + ", ".join(sorted(malformed)))
    versions = [version for version, _ in parsed]
    duplicates = sorted({version for version in versions if versions.count(version) > 1})
    if duplicates:
        raise ValueError("Duplicate SQL migration timestamps: " + ", ".join(duplicates))
    return tuple(sorted(parsed))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate active DANG migration inventory and deployment-baseline readiness"
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail unless a reviewed, replay-ready deployment baseline and all its sources exist",
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[5])
    args = parser.parse_args()

    try:
        manifest = load_baseline_manifest(args.repo_root)
        inventory = migration_source_inventory(args.repo_root)
        missing = missing_active_baseline_sources(args.repo_root)
        deployment_source_error = deployment_baseline_source_error(args.repo_root, manifest)
        baseline_contract_error = deployment_baseline_content_contract_error(args.repo_root, manifest)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"BLOCKED: {exc}")
        return 1

    legacy_count = len(manifest["legacy_applied_history"])
    print(f"Verified: {len(inventory)} active feature SQL sources have valid, unique timestamps.")
    print(f"INFO: {legacy_count} legacy applied migration records are audit-only and excluded from active checks.")

    candidate_ok, candidate_message = reconstructed_candidate_status(args.repo_root)
    print(("INFO: " if candidate_ok else "WARNING: ") + candidate_message)
    print("The reconstructed candidate is not an active baseline and is never deployment-authoritative.")

    deployment = manifest["deployment_baseline"]
    if missing:
        print("BLOCKED: active baseline source files are missing:")
        for version, name in missing:
            print(f"  - {version}_{name}.sql")
        return 1 if args.strict else 0

    if deployment_source_error:
        print(f"BLOCKED: {deployment_source_error}")
        return 1 if args.strict else 0

    if baseline_contract_error:
        print(f"BLOCKED: {baseline_contract_error}")
        return 1 if args.strict else 0

    if deployment["status"] != "ready":
        print("NOT READY: a new authoritative deployment baseline has not been approved and replay-tested.")
        return 1 if args.strict else 0

    print("Verified: separate deployment baseline artifact is tracked outside the feature migration stream.")
    print("Deployment readiness still requires disposable PostgreSQL replay and explicit release approval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
