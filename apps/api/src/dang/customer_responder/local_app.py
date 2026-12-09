"""Opt-in local/staging entrypoint; the standard DANG app remains unchanged by default."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from dang.app import create_app
from dang.customer_responder.knowledge import Catalog
from dang.customer_responder.service import CustomerResponder


def create_local_app() -> FastAPI:
    raw_path = os.environ.get("DANG_CUSTOMER_CATALOG_FILE")
    if not raw_path:
        raise RuntimeError("DANG_CUSTOMER_CATALOG_FILE must be set")
    return create_app(customer_responder=CustomerResponder(Catalog.load(Path(raw_path))))
