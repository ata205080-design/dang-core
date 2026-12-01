"""Shared application-level exception types.

Domain-specific adapters keep their existing exception contracts. These base
types are available for new core services and are not imposed on legacy paths.
"""


class DangError(Exception):
    """Base class for expected DANG application errors."""


class ConfigurationError(DangError):
    """The selected runtime configuration is invalid or incomplete."""


class TenantContextError(DangError):
    """A trusted tenant context is missing or invalid."""


class PermissionDeniedError(DangError):
    """The verified actor is not authorized for an operation."""


class ResourceConflictError(DangError):
    """An operation conflicts with the current durable resource state."""


class DependencyUnavailableError(DangError):
    """A required external dependency is temporarily unavailable."""
