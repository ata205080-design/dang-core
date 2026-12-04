from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

MIGRATION_NAME = re.compile(r"^[0-9]{14}_[a-z0-9_]+\.sql$")
IDENT = r'"?[a-zA-Z_][a-zA-Z0-9_$]*"?'
QUALIFIED = rf'(?:(?P<schema>{IDENT})\s*\.\s*)?(?P<name>{IDENT})'
KNOWN_SCHEMA_QUALIFIED = (
    rf'(?P<schema>"?(?:public|private|auth|storage|extensions|pg_catalog|information_schema)"?)'
    rf'\s*\.\s*(?P<name>{IDENT})'
)

CREATE_TABLE_PATTERN = re.compile(
    rf"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{QUALIFIED}",
    re.IGNORECASE,
)
ALTER_TABLE_PATTERN = re.compile(
    rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{QUALIFIED}",
    re.IGNORECASE,
)

RELATION_PATTERNS = (
    re.compile(rf"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{QUALIFIED}", re.IGNORECASE),
    re.compile(rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{QUALIFIED}", re.IGNORECASE),
    re.compile(rf"\bREFERENCES\s+{QUALIFIED}", re.IGNORECASE),
    re.compile(rf"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b[^;]*?\bON\s+{QUALIFIED}", re.IGNORECASE | re.DOTALL),
    re.compile(rf"\bCREATE\s+TRIGGER\b[^;]*?\bON\s+{QUALIFIED}", re.IGNORECASE | re.DOTALL),
    re.compile(rf"\bCREATE\s+POLICY\b[^;]*?\bON\s+{QUALIFIED}", re.IGNORECASE | re.DOTALL),
    re.compile(
        rf"\b(?:FROM|JOIN|INTO|UPDATE|TRUNCATE\s+TABLE)\s+{KNOWN_SCHEMA_QUALIFIED}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:GRANT|REVOKE)\b[^;]*?\bON\s+TABLE\s+{KNOWN_SCHEMA_QUALIFIED}",
        re.IGNORECASE | re.DOTALL,
    ),
)
FUNCTION_PATTERN = re.compile(
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+{QUALIFIED}", re.IGNORECASE
)
FUNCTION_CALL_PATTERN = re.compile(
    rf"\b(?P<schema>{IDENT})\s*\.\s*(?P<name>{IDENT})\s*\(", re.IGNORECASE
)
EXTENSION_PATTERN = re.compile(r"\bCREATE\s+EXTENSION\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z_][a-zA-Z0-9_]*)", re.IGNORECASE)
ROLE_PATTERN = re.compile(r"\b(?:GRANT|REVOKE)\b[^;]*?\b(?:TO|FROM)\s+([a-zA-Z_][a-zA-Z0-9_]*)", re.IGNORECASE | re.DOTALL)
SPECIAL_REFERENCE_PATTERN = re.compile(r"\b(auth|storage|extensions|private)\s*\.\s*([a-zA-Z_][a-zA-Z0-9_]*)", re.IGNORECASE)

CREATE_TYPE_PATTERN = re.compile(rf"\bCREATE\s+TYPE\s+{QUALIFIED}\s+AS\s+(?:ENUM|RANGE|\()", re.IGNORECASE)
CREATE_SEQUENCE_PATTERN = re.compile(rf"\bCREATE\s+SEQUENCE\s+(?:IF\s+NOT\s+EXISTS\s+)?{QUALIFIED}", re.IGNORECASE)
CREATE_VIEW_PATTERN = re.compile(rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:MATERIALIZED\s+)?VIEW\s+{QUALIFIED}", re.IGNORECASE)
INDEX_TARGET_PATTERN = re.compile(rf"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b[^;]*?\bON\s+{QUALIFIED}", re.IGNORECASE | re.DOTALL)
TRIGGER_TARGET_PATTERN = re.compile(rf"\bCREATE\s+TRIGGER\b[^;]*?\bON\s+{QUALIFIED}", re.IGNORECASE | re.DOTALL)
POLICY_TARGET_PATTERN = re.compile(rf"\bCREATE\s+POLICY\b[^;]*?\bON\s+{QUALIFIED}", re.IGNORECASE | re.DOTALL)
RLS_PATTERN = re.compile(rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{QUALIFIED}[^;]*?\b(?:ENABLE|DISABLE|FORCE|NO\s+FORCE)\s+ROW\s+LEVEL\s+SECURITY", re.IGNORECASE | re.DOTALL)
DEFAULT_PRIVILEGE_PATTERN = re.compile(r"\bALTER\s+DEFAULT\s+PRIVILEGES\b", re.IGNORECASE)
GRANT_STATEMENT_PATTERN = re.compile(r"\b(?:GRANT|REVOKE)\b[^;]*;", re.IGNORECASE | re.DOTALL)

PLATFORM_MANAGED_RELATIONS = {
    "auth.users",
    "information_schema.columns",
    "pg_catalog.pg_attribute",
    "storage.buckets",
    "storage.objects",
}
NON_RELATION_CANDIDATES = {
    # These are function/pattern artifacts, not relation prerequisites.
    "auth.uid",
    "public.public",
}


def _strip_comments(sql: str) -> str:
    """Remove SQL comments while preserving line breaks and quoted content."""
    sql = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), sql, flags=re.DOTALL)
    return re.sub(r"(?m)--[^\n]*", "", sql)


def _normalize_identifier(value: str) -> str:
    return value.replace('"', "").lower()


def _qualified(schema: str | None, name: str) -> str:
    normalized_name = _normalize_identifier(name)
    normalized_schema = _normalize_identifier(schema) if schema else "public"
    return f"{normalized_schema}.{normalized_name}"


def scan_migration(path: Path, sql: str) -> dict:
    source = _strip_comments(sql)
    relations: set[str] = set()
    for pattern in RELATION_PATTERNS:
        for match in pattern.finditer(source):
            relations.add(_qualified(match.group("schema"), match.group("name")))

    created_tables = {
        _qualified(match.group("schema"), match.group("name"))
        for match in CREATE_TABLE_PATTERN.finditer(source)
    }
    altered_tables = {
        _qualified(match.group("schema"), match.group("name"))
        for match in ALTER_TABLE_PATTERN.finditer(source)
    }
    defined_functions = {
        _qualified(match.group("schema"), match.group("name"))
        for match in FUNCTION_PATTERN.finditer(source)
    }
    qualified_call_references = {
        _qualified(match.group("schema"), match.group("name"))
        for match in FUNCTION_CALL_PATTERN.finditer(source)
    }
    extensions = {match.group(1).lower() for match in EXTENSION_PATTERN.finditer(source)}
    roles = {match.group(1).lower() for match in ROLE_PATTERN.finditer(source)}
    special_refs = {
        f"{match.group(1).lower()}.{match.group(2).lower()}"
        for match in SPECIAL_REFERENCE_PATTERN.finditer(source)
    }
    auth_uid_call_count = len(
        re.findall(r"\bauth\s*\.\s*uid\s*\(", source, re.IGNORECASE)
    )
    auth_users_reference_count = len(
        re.findall(r"\bauth\s*\.\s*users\b", source, re.IGNORECASE)
    )
    created_types = {
        _qualified(match.group("schema"), match.group("name"))
        for match in CREATE_TYPE_PATTERN.finditer(source)
    }
    created_sequences = {
        _qualified(match.group("schema"), match.group("name"))
        for match in CREATE_SEQUENCE_PATTERN.finditer(source)
    }
    created_views = {
        _qualified(match.group("schema"), match.group("name"))
        for match in CREATE_VIEW_PATTERN.finditer(source)
    }
    index_targets = {
        _qualified(match.group("schema"), match.group("name"))
        for match in INDEX_TARGET_PATTERN.finditer(source)
    }
    trigger_targets = {
        _qualified(match.group("schema"), match.group("name"))
        for match in TRIGGER_TARGET_PATTERN.finditer(source)
    }
    policy_targets = {
        _qualified(match.group("schema"), match.group("name"))
        for match in POLICY_TARGET_PATTERN.finditer(source)
    }
    rls_targets = {
        _qualified(match.group("schema"), match.group("name"))
        for match in RLS_PATTERN.finditer(source)
    }
    return {
        "migration": path.name,
        "relations": sorted(relations),
        "created_tables": sorted(created_tables),
        "altered_tables": sorted(altered_tables),
        "defined_functions": sorted(defined_functions),
        "qualified_call_references": sorted(qualified_call_references),
        "extensions": sorted(extensions),
        "roles": sorted(roles),
        "special_references": sorted(special_refs),
        "auth_uid_call_count": auth_uid_call_count,
        "auth_users_reference_count": auth_users_reference_count,
        "created_types": sorted(created_types),
        "created_sequences": sorted(created_sequences),
        "created_views": sorted(created_views),
        "index_targets": sorted(index_targets),
        "trigger_targets": sorted(trigger_targets),
        "policy_targets": sorted(policy_targets),
        "rls_targets": sorted(rls_targets),
        "grant_statement_count": len(GRANT_STATEMENT_PATTERN.findall(source)),
        "default_privilege_statement_count": len(DEFAULT_PRIVILEGE_PATTERN.findall(source)),
        "security_definer_marker_count": len(re.findall(r"\bSECURITY\s+DEFINER\b", source, re.IGNORECASE)),
        "search_path_marker_count": len(re.findall(r"\bSET\s+search_path\b", source, re.IGNORECASE)),
    }


def build_inventory(repo_root: Path) -> dict:
    migrations_dir = repo_root / "supabase/migrations"
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"Migration directory not found: {migrations_dir}")
    paths = sorted(path for path in migrations_dir.glob("*.sql") if MIGRATION_NAME.fullmatch(path.name))
    malformed = sorted(path.name for path in migrations_dir.glob("*.sql") if not MIGRATION_NAME.fullmatch(path.name))
    if malformed:
        raise ValueError("Malformed migration filenames: " + ", ".join(malformed))

    entries = [scan_migration(path, path.read_text(encoding="utf-8")) for path in paths]
    relation_sources: dict[str, set[str]] = defaultdict(set)
    created_table_sources: dict[str, set[str]] = defaultdict(set)
    altered_table_sources: dict[str, set[str]] = defaultdict(set)
    function_definitions: dict[str, set[str]] = defaultdict(set)
    qualified_call_sources: dict[str, set[str]] = defaultdict(set)
    extensions: dict[str, set[str]] = defaultdict(set)
    roles: dict[str, set[str]] = defaultdict(set)
    special_references: dict[str, set[str]] = defaultdict(set)
    object_source_fields = (
        "created_types",
        "created_sequences",
        "created_views",
        "index_targets",
        "trigger_targets",
        "policy_targets",
        "rls_targets",
    )
    object_sources = {field: defaultdict(set) for field in object_source_fields}
    grant_statement_count = 0
    default_privilege_statement_count = 0
    security_definer_marker_count = 0
    search_path_marker_count = 0
    auth_uid_call_count = 0
    auth_users_reference_count = 0

    for entry in entries:
        migration = entry["migration"]
        for value in entry["relations"]:
            relation_sources[value].add(migration)
        for value in entry["created_tables"]:
            created_table_sources[value].add(migration)
        for value in entry["altered_tables"]:
            altered_table_sources[value].add(migration)
        for value in entry["defined_functions"]:
            function_definitions[value].add(migration)
        for value in entry["qualified_call_references"]:
            qualified_call_sources[value].add(migration)
        for value in entry["extensions"]:
            extensions[value].add(migration)
        for value in entry["roles"]:
            roles[value].add(migration)
        for value in entry["special_references"]:
            special_references[value].add(migration)
        for field in object_source_fields:
            for value in entry[field]:
                object_sources[field][value].add(migration)
        grant_statement_count += entry["grant_statement_count"]
        default_privilege_statement_count += entry["default_privilege_statement_count"]
        security_definer_marker_count += entry["security_definer_marker_count"]
        search_path_marker_count += entry["search_path_marker_count"]
        auth_uid_call_count += entry["auth_uid_call_count"]
        auth_users_reference_count += entry["auth_users_reference_count"]

    defined_function_names = set(function_definitions)
    platform_function_schemas = {
        "auth",
        "extensions",
        "information_schema",
        "pg_catalog",
        "storage",
    }
    baseline_function_prerequisite_candidates = {
        key: sorted(value)
        for key, value in sorted(qualified_call_sources.items())
        if key not in defined_function_names
        and key not in relation_sources
        and key.split(".", 1)[0] not in platform_function_schemas
    }

    return {
        "migration_count": len(entries),
        "migrations": entries,
        "relations": {key: sorted(value) for key, value in sorted(relation_sources.items())},
        "created_tables": {key: sorted(value) for key, value in sorted(created_table_sources.items())},
        "altered_tables": {key: sorted(value) for key, value in sorted(altered_table_sources.items())},
        "platform_managed_relation_references": sorted(
            (set(relation_sources) - set(created_table_sources)) & PLATFORM_MANAGED_RELATIONS
        ),
        "excluded_non_relation_candidates": sorted(
            (set(relation_sources) - set(created_table_sources)) & NON_RELATION_CANDIDATES
        ),
        "baseline_prerequisite_candidates": sorted(
            (set(relation_sources) - set(created_table_sources))
            - PLATFORM_MANAGED_RELATIONS
            - NON_RELATION_CANDIDATES
        ),
        "baseline_prerequisite_sources": {
            key: sorted(value)
            for key, value in sorted(relation_sources.items())
            if key in (
                (set(relation_sources) - set(created_table_sources))
                - PLATFORM_MANAGED_RELATIONS
                - NON_RELATION_CANDIDATES
            )
        },
        "function_definitions": {key: sorted(value) for key, value in sorted(function_definitions.items())},
        "qualified_call_sources": {key: sorted(value) for key, value in sorted(qualified_call_sources.items())},
        "baseline_function_prerequisite_candidates": baseline_function_prerequisite_candidates,
        "extensions": {key: sorted(value) for key, value in sorted(extensions.items())},
        "roles": {key: sorted(value) for key, value in sorted(roles.items())},
        "special_references": {key: sorted(value) for key, value in sorted(special_references.items())},
        **{
            field: {key: sorted(value) for key, value in sorted(object_sources[field].items())}
            for field in object_source_fields
        },
        "grant_statement_count": grant_statement_count,
        "default_privilege_statement_count": default_privilege_statement_count,
        "security_definer_marker_count": security_definer_marker_count,
        "search_path_marker_count": search_path_marker_count,
        "auth_uid_call_count": auth_uid_call_count,
        "auth_users_reference_count": auth_users_reference_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a heuristic dependency inventory for DANG clean-install baseline review"
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--json", action="store_true", help="Print the full inventory as JSON")
    args = parser.parse_args()
    try:
        inventory = build_inventory(args.repo_root)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"BLOCKED: {exc}")
        return 1
    if args.json:
        print(json.dumps(inventory, indent=2, sort_keys=True))
    else:
        print(f"Scanned {inventory['migration_count']} timestamped feature migrations.")
        print(f"Relation identifiers: {len(inventory['relations'])}")
        print(f"Feature-owned table definitions: {len(inventory['created_tables'])}")
        print(f"Platform-managed relation references: {len(inventory['platform_managed_relation_references'])}")
        print(f"Excluded non-relation candidates: {len(inventory['excluded_non_relation_candidates'])}")
        print(f"Baseline prerequisite relation candidates: {len(inventory['baseline_prerequisite_candidates'])}")
        if inventory["baseline_prerequisite_candidates"]:
            print("Prerequisite candidates: " + ", ".join(inventory["baseline_prerequisite_candidates"]))
        print(f"Function definitions: {len(inventory['function_definitions'])}")
        print(f"Qualified call-like references: {len(inventory['qualified_call_sources'])}")
        print(f"Baseline function prerequisite candidates: {len(inventory['baseline_function_prerequisite_candidates'])}")
        if inventory["baseline_function_prerequisite_candidates"]:
            print("Function prerequisite candidates: " + ", ".join(inventory["baseline_function_prerequisite_candidates"]))
        print(f"Extensions: {', '.join(inventory['extensions']) or 'none detected'}")
        print(f"Referenced roles: {', '.join(inventory['roles']) or 'none detected'}")
        print(f"Special-schema references: {len(inventory['special_references'])}")
        print(f"Created SQL types: {len(inventory['created_types'])}")
        print(f"Created sequences: {len(inventory['created_sequences'])}")
        print(f"Created views: {len(inventory['created_views'])}")
        print(f"Index target relations: {len(inventory['index_targets'])}")
        print(f"Trigger target relations: {len(inventory['trigger_targets'])}")
        print(f"Policy target relations: {len(inventory['policy_targets'])}")
        print(f"RLS target relations: {len(inventory['rls_targets'])}")
        print(f"GRANT/REVOKE statements: {inventory['grant_statement_count']}")
        print(f"ALTER DEFAULT PRIVILEGES statements: {inventory['default_privilege_statement_count']}")
        print(f"SECURITY DEFINER markers: {inventory['security_definer_marker_count']}")
        print(f"search_path markers: {inventory['search_path_marker_count']}")
        print(f"auth.uid() call sites: {inventory['auth_uid_call_count']}")
        print(f"auth.users reference sites: {inventory['auth_users_reference_count']}")
        print("NOTE: heuristic source inventory only; review SQL bodies, dynamic SQL, grants, RLS, and bootstrap prerequisites manually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
