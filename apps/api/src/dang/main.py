"""Stable ASGI application factory entrypoint.

The application is created by the deployment server after environment variables
are loaded; importing this module does not eagerly connect to external services.
"""

from dang.app import create_app

__all__ = ["create_app"]
