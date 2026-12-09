from dang.workflows.engine import WorkflowEngine
from dang.workflows.persistence import SupabaseWorkflowRepository
from dang.workflows.execution import WorkflowNodeExecutor


def build_workflow_engine(client) -> WorkflowEngine:
    """Compose the coordinator over the shared trusted Supabase REST client."""
    return WorkflowEngine(SupabaseWorkflowRepository(client))


def build_workflow_node_executor(agent_core, identity_provider) -> WorkflowNodeExecutor:
    """Reuse AgentCore and the shared identity provider for privileged workflow nodes."""
    return WorkflowNodeExecutor(agent_core, identity_provider=identity_provider)


__all__ = ["build_workflow_engine", "build_workflow_node_executor"]
