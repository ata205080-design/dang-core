"""Small deterministic role checks; never delegate authorization to an LLM."""

from collections.abc import Collection

ORGANIZATION_ROLES = frozenset({"owner", "admin", "manager", "operator", "viewer"})


def role_is_allowed(role: str, allowed_roles: Collection[str]) -> bool:
    """Return true only for a known organization role explicitly allowed."""
    return role in ORGANIZATION_ROLES and role in allowed_roles


def require_role(role: str, allowed_roles: Collection[str]) -> None:
    """Raise PermissionError unless a verified role is explicitly allowed."""
    if not role_is_allowed(role, allowed_roles):
        raise PermissionError("The verified organization role is not permitted")
