from __future__ import annotations

from uuid import UUID

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.contracts import RiskLevel, ToolDefinition
from dang.tools.registry import ToolRegistry


class SupabaseToolRegistry(ToolRegistry):
    """Reads tool and workflow allowlists from the existing DANG schema."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    async def list_available(self, organization_id: UUID) -> list[ToolDefinition]:
        rows = await self._client.select_many(
            "tool_registry",
            {
                "select": "tool_key",
                "organization_id": f"eq.{organization_id}",
                "is_enabled": "eq.true",
                "order": "tool_key.asc",
            },
            max_rows=100,
        )
        tool_ids = [
            row["tool_key"]
            for row in rows
            if isinstance(row.get("tool_key"), str)
        ]
        if len(set(tool_ids)) != len(tool_ids):
            raise ValueError("Tool registry returned duplicate tool IDs")
        definitions = []
        for tool_id in tool_ids:
            definition = await self.get(organization_id, tool_id)
            if definition is not None:
                definitions.append(definition)
        return definitions

    async def get(self, organization_id: UUID, tool_id: str) -> ToolDefinition | None:
        row = await self._client.select_one(
            "tool_registry",
            {
                "select": "organization_id,tool_key,description,is_enabled,risk_level,required_roles,config",
                "organization_id": f"eq.{organization_id}",
                "tool_key": f"eq.{tool_id}",
                "is_enabled": "eq.true",
                "limit": "1",
            },
        )
        if row is None:
            return None

        config = row.get("config") or {}
        if not isinstance(config, dict):
            raise TypeError("Tool registry config must be a JSON object")
        provider = config.get("execution_provider", "n8n")
        if not isinstance(provider, str) or provider not in {"local", "api", "mcp", "n8n"}:
            raise ValueError("Tool config has an unsupported execution_provider")

        tool_risk = RiskLevel(row["risk_level"])
        input_schema = config.get("input_schema")
        if not isinstance(input_schema, dict):
            raise TypeError("Tool config must define input_schema")

        tool_roles = row.get("required_roles") or []
        if not isinstance(tool_roles, list) or not tool_roles:
            raise ValueError("Tool registry required_roles must be a non-empty array")

        workflow_id = None
        execution_target_ref = config.get("execution_target_ref")
        if provider == "n8n":
            if execution_target_ref is not None:
                raise ValueError("n8n tool config cannot define execution_target_ref")
        elif (
            not isinstance(execution_target_ref, str)
            or not execution_target_ref
            or len(execution_target_ref) > 128
        ):
            raise ValueError("Non-n8n tool config must define a valid execution_target_ref")
        effective_roles = set(tool_roles)
        if provider == "n8n":
            # Backward-compatible legacy path: existing rows without an explicit
            # provider continue to resolve their workflow exactly as before.
            workflow_key = config.get("workflow_key")
            if not isinstance(workflow_key, str) or not workflow_key:
                raise ValueError("n8n tool config must define workflow_key")
            workflow = await self._client.select_one(
                "workflow_registry",
                {
                    "select": "workflow_key,n8n_workflow_id,is_enabled,risk_level,required_roles",
                    "organization_id": f"eq.{organization_id}",
                    "workflow_key": f"eq.{workflow_key}",
                    "is_enabled": "eq.true",
                    "limit": "1",
                },
            )
            if workflow is None or not workflow.get("n8n_workflow_id"):
                return None
            workflow_risk = RiskLevel(workflow["risk_level"])
            if _risk_rank(workflow_risk) < _risk_rank(tool_risk):
                raise ValueError("Workflow risk level is lower than the registered tool risk")
            workflow_roles = workflow.get("required_roles") or []
            if not isinstance(workflow_roles, list) or not workflow_roles:
                raise ValueError("Workflow registry required_roles must be a non-empty array")
            effective_roles.intersection_update(workflow_roles)
            workflow_id = workflow["n8n_workflow_id"]

        if not effective_roles:
            return None

        return ToolDefinition(
            tool_id=row["tool_key"],
            version=str(config.get("version", "1.0.0")),
            description=row.get("description") or row["tool_key"],
            organization_id=organization_id,
            enabled=bool(row["is_enabled"]),
            allowed_roles=effective_roles,
            risk_level=tool_risk,
            approval_required=bool(
                config.get(
                    "approval_required",
                    tool_risk in {RiskLevel.HIGH, RiskLevel.CRITICAL},
                )
            ),
            execution_provider=provider,
            execution_target_ref=execution_target_ref,
            workflow_id=workflow_id,
            input_schema=input_schema,
            output_schema=config.get("output_schema") or {},
            timeout_seconds=int(config.get("timeout_seconds", 30)),
        )


def _risk_rank(level: RiskLevel) -> int:
    return {
        RiskLevel.LOW: 1,
        RiskLevel.MEDIUM: 2,
        RiskLevel.HIGH: 3,
        RiskLevel.CRITICAL: 4,
    }[level]
