from dang.workflows.engine import WorkflowEngine
from dang.workflows.persistence import SupabaseWorkflowRepository


def build_workflow_engine(client) -> WorkflowEngine:
    """Compose the coordinator over the shared trusted Supabase REST client."""
    return WorkflowEngine(SupabaseWorkflowRepository(client))


__all__ = ["build_workflow_engine"]
