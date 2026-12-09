"""Shared FastAPI runtime dependencies.

All API routers resolve services from the single application runtime assembled by
`create_app`. This keeps domain routers connected to the same tenant-aware
service instances and avoids constructing parallel service graphs per route.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Request, status

if TYPE_CHECKING:
    from dang.audio.live_gateway import LiveGateway
    from dang.audio.runtime import StaffVoiceRuntime
    from dang.customer_responder.service import CustomerResponder
    from dang.providers.gemini_catalog import GeminiCatalog
    from dang.providers.gemini_free_chat import GeminiFreeChat


@dataclass(frozen=True, slots=True)
class RuntimeDependencies:
    """The single service graph owned by one FastAPI application instance."""

    supabase_rest: Any
    audit_writer: Any
    identity_provider: Any
    billing_service: Any
    recovery_batch_runner: Any | None
    knowledge_runtime: Any | None
    knowledge_scheduler: Any | None
    agent_core: Any | None
    operation_worker: Any | None
    operation_ledger: Any | None
    operation_scheduler: Any | None
    operation_worker_webhook_key: str
    conversation_store: Any | None
    conversation_memory_service: Any | None
    workflow_engine: Any | None
    workflow_node_executor: Any | None = None
    workflow_trigger_service: Any | None = None
    workflow_scheduler: Any | None = None
    customer_responder: CustomerResponder | None = None
    staff_voice: StaffVoiceRuntime | None = None
    gemini_catalog: GeminiCatalog | None = None
    live_gateway: LiveGateway | None = None
    gemini_free_chat: GeminiFreeChat | None = None


def get_runtime(request: Request) -> RuntimeDependencies:
    """Resolve the application-wide dependency graph for a request."""
    runtime = getattr(request.app.state, "runtime", None)
    if not isinstance(runtime, RuntimeDependencies):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Application runtime is not configured",
        )
    return runtime


def get_agent_core(request: Request) -> Any | None:
    return get_runtime(request).agent_core


def get_identity_provider(request: Request) -> Any:
    return get_runtime(request).identity_provider


def get_knowledge_runtime(request: Request) -> Any | None:
    return get_runtime(request).knowledge_runtime


def get_billing_service(request: Request) -> Any:
    return get_runtime(request).billing_service


__all__ = [
    "RuntimeDependencies",
    "get_agent_core",
    "get_billing_service",
    "get_identity_provider",
    "get_knowledge_runtime",
    "get_runtime",
]
