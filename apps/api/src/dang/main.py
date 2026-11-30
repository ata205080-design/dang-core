"""ASGI application factory entrypoint.

Use `uvicorn dang.main:create_app --factory` for deployments that need the
DANG application factory. Importing this module does not instantiate the app
or require production credentials.
"""

from dang.app import create_app

__all__ = ["create_app"]
