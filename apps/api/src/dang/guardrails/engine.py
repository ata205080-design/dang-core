from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from jsonschema import Draft202012Validator, SchemaError, ValidationError

from dang.planner.bindings import ArgumentBindingError, get_json_pointer, parse_json_pointer
from dang.planner.planner import ExecutionPlan
from dang.tools.contracts import RiskLevel, TrustedExecutionContext
from dang.tools.policy import PolicyDenied, authorize_tool
from dang.tools.registry import ToolRegistry


class GuardrailDenied(RuntimeError):
    """Raised when a proposed plan is no longer authorized by trusted policy."""


@dataclass(frozen=True)
class GuardedStep:
    step_id: str
    tool_id: str | None
    approval_required: bool


@dataclass(frozen=True)
class GuardrailDecision:
    plan_id: UUID
    status: Literal["allowed", "approval_required"]
    steps: tuple[GuardedStep, ...]


class GuardrailEngine:
    """Revalidates every planned action against live tenant policy before execution."""

    def __init__(self, *, tool_registry: ToolRegistry, max_plan_steps: int = 12) -> None:
        if not 1 <= max_plan_steps <= 12:
            raise ValueError("Guardrail plan step limit must be between 1 and 12")
        self._tool_registry = tool_registry
        self._max_plan_steps = max_plan_steps

    async def evaluate_plan(
        self,
        *,
        plan: ExecutionPlan,
        context: TrustedExecutionContext,
    ) -> GuardrailDecision:
        if context.organization_id.int == 0 or context.user_id.int == 0:
            raise GuardrailDenied("Trusted execution context is incomplete")
        if not plan.steps or len(plan.steps) > self._max_plan_steps:
            raise GuardrailDenied("Plan exceeds the permitted number of steps")

        respond_positions = [
            index for index, step in enumerate(plan.steps) if step.kind == "respond"
        ]
        if len(respond_positions) > 1 or (
            respond_positions and respond_positions[0] != len(plan.steps) - 1
        ):
            raise GuardrailDenied("Response-only step must be unique and final")

        guarded_steps: list[GuardedStep] = []
        approval_required = False
        seen_step_ids: set[str] = set()
        prior_tool_steps: set[str] = set()
        for step in plan.steps:
            if step.step_id in seen_step_ids:
                raise GuardrailDenied("Plan contains duplicate step IDs")
            if any(dependency not in seen_step_ids for dependency in step.depends_on):
                raise GuardrailDenied("Plan dependency graph is invalid")
            seen_step_ids.add(step.step_id)

            if step.kind == "respond":
                if step.tool is not None or step.arguments or step.bindings:
                    raise GuardrailDenied("Response-only step contains executable data")
                guarded_steps.append(
                    GuardedStep(step.step_id, None, False)
                )
                continue

            if step.tool is None:
                raise GuardrailDenied("Tool step is missing its registered tool definition")
            binding_targets: set[str] = set()
            for binding in step.bindings:
                if (
                    binding.source_step_id not in step.depends_on
                    or binding.source_step_id not in prior_tool_steps
                ):
                    raise GuardrailDenied("Argument binding source is not a prior tool dependency")
                if binding.target_pointer in binding_targets:
                    raise GuardrailDenied("Argument binding targets must be unique")
                try:
                    parse_json_pointer(binding.source_pointer)
                    get_json_pointer(step.arguments, binding.target_pointer)
                except ArgumentBindingError as exc:
                    raise GuardrailDenied("Argument binding pointer is invalid") from exc
                binding_targets.add(binding.target_pointer)

            try:
                current_tool = await self._tool_registry.get(
                    context.organization_id,
                    step.tool.tool_id,
                )
            except Exception as exc:
                raise GuardrailDenied("Current tool policy could not be loaded") from exc
            if current_tool is None:
                raise GuardrailDenied("Tool is no longer available to the active organization")
            if (
                current_tool.version != step.tool.version
                or current_tool.input_schema != step.tool.input_schema
                or current_tool.workflow_id != step.tool.workflow_id
            ):
                raise GuardrailDenied("Tool definition changed after the plan was created")

            try:
                authorize_tool(current_tool, context)
                Draft202012Validator.check_schema(current_tool.input_schema)
                Draft202012Validator(current_tool.input_schema).validate(step.arguments)
            except (PolicyDenied, SchemaError, ValidationError, TypeError) as exc:
                raise GuardrailDenied("Tool action failed current authorization or schema validation") from exc

            requires_approval = (
                current_tool.approval_required
                or current_tool.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
            )
            approval_required = approval_required or requires_approval
            guarded_steps.append(
                GuardedStep(step.step_id, current_tool.tool_id, requires_approval)
            )
            prior_tool_steps.add(step.step_id)

        return GuardrailDecision(
            plan_id=plan.plan_id,
            status="approval_required" if approval_required else "allowed",
            steps=tuple(guarded_steps),
        )
