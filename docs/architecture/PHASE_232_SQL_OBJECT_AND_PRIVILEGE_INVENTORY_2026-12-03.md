# Phase 232 — SQL Object and Privilege Inventory

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Implementation commit verified: `e51b32512e61d1b82150f692ec37102274d15223`

## Implemented

Extended `scripts/audit_clean_install_dependencies.py` to inventory additional clean-install dependencies across the 53 active timestamped feature migrations:

- SQL types, sequences and views.
- Relations targeted by indexes, triggers, policies and RLS statements.
- GRANT/REVOKE statement count and ALTER DEFAULT PRIVILEGES statements.
- SECURITY DEFINER and SET search_path markers.
- Source-linked object target mappings in JSON output.

Focused tests cover type, sequence, view, index, trigger, policy, RLS, grant, default-privilege, SECURITY DEFINER and search_path recognition. The Python Quality workflow runs the scanner on every applicable change.

## Verified source inventory

| Inventory signal | Result |
|---|---:|
| Active timestamped feature migrations scanned | 53 |
| Feature-owned table definitions | 20 |
| Application baseline prerequisite candidates | 11 |
| Platform-managed relation references | 5 |
| Non-relation parser artifacts excluded | 2 |
| Function definitions | 70 |
| Qualified call-like references | 118 |
| Special-schema references | 14 |
| Created SQL types | 0 |
| Created sequences | 0 |
| Created views | 0 |
| Unique index target relations | 21 |
| Unique trigger target relations | 4 |
| Unique policy target relations | 9 |
| Unique RLS target relations | 18 |
| GRANT/REVOKE statements | 230 |
| ALTER DEFAULT PRIVILEGES statements | 0 |
| SECURITY DEFINER marker occurrences | 74 |
| SET search_path marker occurrences | 100 |

These are source-pattern inventory metrics, not catalog counts. Target-relation counts are distinct relation identifiers, not counts of individual indexes, triggers, policies or RLS clauses. SECURITY DEFINER and search_path values are marker occurrences, not unique function counts.

The existing SQL privilege contract independently reported that 56 application SECURITY DEFINER functions passed owner, search_path and anon/PUBLIC ACL checks, and that effective service_role/authenticated grants were verified for those functions.

## CI evidence

All three applicable workflows passed on `e51b32512e61d1b82150f692ec37102274d15223`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47152580482 | success |
| Google Play RTDN Ordering SQL | 47152580642 | success |
| Squid Egress Proxy Runtime | 47152580445 | success |

Python Quality reported:
- 1,187 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- 53 active migration sources validated.
- The heuristic dependency inventory completed successfully.

## Important finding: default privileges

No active feature migration declares `ALTER DEFAULT PRIVILEGES`. This is not proof that no default privileges are needed. The authoritative baseline must explicitly define and verify intended default privileges for the target deployment roles, including future objects created by migrations. Effective grants must be checked after replay rather than inferred from GRANT statements alone.

## Remaining limitations

This scanner remains heuristic and does not fully parse SQL. It does not prove:
- Column-level type/default/identity dependencies or enum/domain usage.
- Complete function body dependencies, dynamic SQL, overload signatures or dependency order.
- Effective privileges after role inheritance, ownership and default privileges.
- Complete RLS semantics, policy expressions, trigger function behavior or Storage bucket policies.
- Supabase-managed Auth/Storage provisioning parity.
- The exact catalog state of the intended production database.

The 11 application prerequisite candidates remain subject to authoritative schema confirmation. The seven legacy migration records remain audit-only and must not be reconstructed.

## Safety and gate

- No live Supabase project was accessed or changed.
- No migration or baseline SQL was applied.
- No deployment or PR merge occurred.

**Phase 232 inventory implementation and CI gate: PASS.**
**Authoritative clean-install baseline: NOT READY.**

Next: build a reviewed schema-object matrix from authoritative schema evidence, including columns, custom types, constraints, grants, default privileges, RLS, triggers, functions and Storage configuration; then replay the separate baseline and all 53 ordered feature migrations in a fresh disposable PostgreSQL 17 environment.
