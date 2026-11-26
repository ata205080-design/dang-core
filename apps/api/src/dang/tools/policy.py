from __future__ import annotations

from dang.tools.contracts import RiskLevel, ToolDefinition, TrustedExecutionContext


class PolicyDenied(Exception):
    pass


def authorize_tool(tool: ToolDefinition, context: TrustedExecutionContext) -> None:
    if not tool.enabled:
        raise PolicyDenied("Tool is disabled")
    if tool.organization_id is not None and tool.organization_id != context.organization_id:
        raise PolicyDenied("Tool does not belong to the active organization")
    if context.role not in tool.allowed_roles:
        raise PolicyDenied("The current role is not allowed to use this tool")
    if f"tool:{tool.tool_id}:execute" not in context.permissions:
        raise PolicyDenied("The required execution permission is missing")
    if tool.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL} and not tool.approval_required:
        raise PolicyDenied("High-risk and critical tools must require human approval")
