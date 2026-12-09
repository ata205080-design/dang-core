from dang.workflows.context import WorkflowContextCodec
from dang.workflows.engine import WorkflowEngine
from dang.workflows.persistence import SupabaseWorkflowRepository
from dang.workflows.execution import WorkflowNodeExecutor
from dang.workflows.triggers import WorkflowTriggerService


def build_workflow_engine(
    client, *, context_codec: WorkflowContextCodec | None = None
) -> WorkflowEngine:
    """Compose the coordinator over the shared trusted Supabase REST client."""
    return WorkflowEngine(SupabaseWorkflowRepository(client), context_codec=context_codec)


def build_workflow_node_executor(agent_core, identity_provider) -> WorkflowNodeExecutor:
    """Reuse AgentCore and the shared identity provider for privileged workflow nodes."""
    return WorkflowNodeExecutor(agent_core, identity_provider=identity_provider)


def build_workflow_trigger_service(engine: WorkflowEngine) -> WorkflowTriggerService:
    """Compose manual and trusted internal triggers over the shared coordinator."""
    return WorkflowTriggerService(engine)


__all__ = [
    "build_workflow_engine",
    "build_workflow_node_executor",
    "build_workflow_trigger_service",
]
