"""Production ASGI entrypoint for the DANG FastAPI application.

Run with:

    uvicorn dang.main:create_app --factory

The factory form is intentional: configuration is validated and external
clients are constructed when the server process starts, not when this module
is imported by tests, migrations, CLI tools or application workers.

For embedded deployments, import create_app and call it from the process
bootstrap after its environment and secrets have been provisioned.
"""

from fastapi import FastAPI

from dang.app import create_app as _create_app


def create_app() -> FastAPI:
    """Create one fully wired DANG FastAPI application instance."""
    return _create_app()


# Explicit alias for process managers that prefer a descriptive factory name.
app_factory = create_app

__all__ = ["app_factory", "create_app"]
