from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator, ValidationError
from pydantic import BaseModel, ConfigDict, Field

from dang.planner.bindings import get_json_pointer, parse_json_pointer
from dang.planner.planner import (
    ArgumentBinding,
    ExecutionPlan,
    PlannedStep,
)
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionResult,
)


class ResumeContractError(ValueError):
    """Raised when a persisted Agent plan cannot be safely reconstructed."""


class CompletedStepRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step_id: str = Field(min_length=1, max_length=32)
    result: dict[str, Any]


class AgentResumeEnvelope(BaseModel):
    """Versioned, bounded state needed to reconstruct a validated Agent plan."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = Field(ge=1, le=1)
    organization_id: UUID
    actor_id: UUID
    request_id: UUID
    plan: dict[str, Any]
    completed_steps: tuple[CompletedStepRecord, ...] = ()


_MAX_RESUME_BYTES = 40 * 1024
_SENSITIVE_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credential",
    "api_key",
    "apikey",
)


def _reject_sensitive_fields(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(part in normalized for part in _SENSITIVE_KEY_PARTS):
                raise ResumeContractError("RESUME_STATE_CONTAINS_SENSITIVE_FIELD")
            _reject_sensitive_fields(child)
    elif isinstance(value, list):
        for item in value:
            _reject_sensitive_fields(item)


def _plan_payload(plan: ExecutionPlan) -> dict[str, Any]:
    steps = []
    for step in plan.steps:
        steps.append(
            {
                "step_id": step.step_id,
                "kind": step.kind,
                "purpose": step.purpose,
                "arguments": step.arguments,
                "depends_on": list(step.depends_on),
                "tool_id": step.tool.tool_id if step.tool else None,
                "tool_version": step.tool.version if step.tool else None,
                "risk_level": step.risk_level.value,
                "approval_required": step.approval_required,
                "bindings": [
                    {
                        "target_pointer": binding.target_pointer,
                        "source_step_id": binding.source_step_id,
                        "source_pointer": binding.source_pointer,
                    }
                    for binding in step.bindings
                ],
            }
        )
    return {
        "plan_id": str(plan.plan_id),
        "goal": plan.goal,
        "steps": steps,
        "final_response_instructions": plan.final_response_instructions,
    }


def encode_resume_envelope(
    *,
    plan: ExecutionPlan,
    organization_id: UUID,
    actor_id: UUID,
    request_id: UUID,
    completed_results: tuple[tuple[str, ToolExecutionResult], ...] = (),
) -> dict[str, Any]:
    """Serialize a plan and only successful step outputs; never persist tool definitions."""
    completed = []
    for step in plan.steps:
        if step.kind == "tool" and (
            step.tool is None
            or not step.tool.enabled
            or step.tool.organization_id not in {None, organization_id}
        ):
            raise ResumeContractError("RESUME_TOOL_SCOPE_OR_ENABLEMENT_INVALID")
    plan_tool_steps = [step.step_id for step in plan.steps if step.kind == "tool"]
    plan_tools = {
        step.step_id: step.tool
        for step in plan.steps
        if step.kind == "tool"
    }
    seen: set[str] = set()
    for step_id, result in completed_results:
        if step_id in seen:
            raise ResumeContractError("RESUME_DUPLICATE_COMPLETED_STEP")
        if result.status != ExecutionStatus.SUCCEEDED or result.result is None:
            raise ResumeContractError("RESUME_ONLY_SUCCESSFUL_STEP_RESULTS_ALLOWED")
        if result.request_id != request_id:
            raise ResumeContractError("RESUME_RESULT_REQUEST_SCOPE_MISMATCH")
        if step_id not in plan_tool_steps or len(seen) >= len(plan_tool_steps):
            raise ResumeContractError("RESUME_COMPLETED_STEP_INVALID")
        if plan_tool_steps[len(seen)] != step_id:
            raise ResumeContractError("RESUME_COMPLETED_STEP_ORDER_INVALID")
        tool = plan_tools.get(step_id)
        if tool is None:
            raise ResumeContractError("RESUME_COMPLETED_STEP_INVALID")
        if tool.output_schema:
            try:
                Draft202012Validator(tool.output_schema).validate(result.result)
            except ValidationError as exc:
                raise ResumeContractError(
                    "RESUME_COMPLETED_RESULT_SCHEMA_INVALID"
                ) from exc
        seen.add(step_id)
        completed.append(
            {
                "step_id": step_id,
                "result": result.model_dump(mode="json"),
            }
        )
    payload = AgentResumeEnvelope(
        schema_version=1,
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        plan=_plan_payload(plan),
        completed_steps=tuple(completed),
    ).model_dump(mode="json")
    _reject_sensitive_fields(payload)
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ResumeContractError("RESUME_STATE_NOT_JSON") from exc
    if len(encoded) > _MAX_RESUME_BYTES:
        raise ResumeContractError("RESUME_STATE_TOO_LARGE")
    return payload


def restore_resume_envelope(
    payload: dict[str, Any],
    *,
    current_tools: tuple[ToolDefinition, ...] | list[ToolDefinition],
    organization_id: UUID,
    actor_id: UUID,
    request_id: UUID,
    actor_role: str,
) -> tuple[ExecutionPlan, dict[str, ToolExecutionResult]]:
    """Rebuild only against current tenant/role-authorized tool definitions."""
    if not isinstance(payload, dict):
        raise ResumeContractError("RESUME_STATE_INVALID")
    _reject_sensitive_fields(payload)
    try:
        envelope = AgentResumeEnvelope.model_validate(payload)
        encoded = json.dumps(
            envelope.model_dump(mode="json"),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except Exception as exc:
        if isinstance(exc, ResumeContractError):
            raise
        raise ResumeContractError("RESUME_STATE_INVALID") from exc
    if len(encoded) > _MAX_RESUME_BYTES:
        raise ResumeContractError("RESUME_STATE_TOO_LARGE")
    if (
        envelope.organization_id != organization_id
        or envelope.actor_id != actor_id
        or envelope.request_id != request_id
    ):
        raise ResumeContractError("RESUME_TENANT_ACTOR_OR_REQUEST_MISMATCH")

    available: dict[str, ToolDefinition] = {}
    for tool in current_tools:
        if (
            tool.enabled
            and actor_role.strip().lower()
            in {role.strip().lower() for role in tool.allowed_roles}
            and tool.organization_id in {None, organization_id}
        ):
            existing = available.get(tool.tool_id)
            if existing is not None and existing != tool:
                raise ResumeContractError("RESUME_TOOL_CATALOG_AMBIGUOUS")
            available[tool.tool_id] = tool

    raw_plan = envelope.plan
    if not isinstance(raw_plan, dict) or not isinstance(raw_plan.get("steps"), list):
        raise ResumeContractError("RESUME_PLAN_INVALID")
    try:
        if set(raw_plan) != {
            "plan_id", "goal", "steps", "final_response_instructions"
        }:
            raise ResumeContractError("RESUME_PLAN_INVALID")
        if (
            not isinstance(raw_plan["goal"], str)
            or not 1 <= len(raw_plan["goal"].strip()) <= 500
            or not isinstance(raw_plan["final_response_instructions"], str)
            or not 1 <= len(raw_plan["final_response_instructions"].strip()) <= 1000
        ):
            raise ResumeContractError("RESUME_PLAN_TEXT_INVALID")
        if not 1 <= len(raw_plan["steps"]) <= 12:
            raise ResumeContractError("RESUME_PLAN_STEP_LIMIT_INVALID")
        respond_count = sum(
            isinstance(item, dict) and item.get("kind") == "respond"
            for item in raw_plan["steps"]
        )
        if respond_count > 1 or any(
            isinstance(item, dict) and item.get("kind") == "respond"
            for item in raw_plan["steps"][:-1]
        ):
            raise ResumeContractError("RESUME_PLAN_RESPOND_STEP_INVALID")
        plan_id = UUID(raw_plan["plan_id"])
        steps: list[PlannedStep] = []
        seen_ids: set[str] = set()
        prior_tool_steps: set[str] = set()
        expected_step_fields = {
            "step_id", "kind", "purpose", "arguments", "depends_on",
            "tool_id", "tool_version", "risk_level", "approval_required", "bindings",
        }
        for raw in raw_plan["steps"]:
            if not isinstance(raw, dict) or set(raw) != expected_step_fields:
                raise ResumeContractError("RESUME_PLAN_STEP_INVALID")
            step_id = raw["step_id"]
            kind = raw["kind"]
            valid_tool_step_id = (
                isinstance(step_id, str)
                and re.fullmatch(r"step_[1-9][0-9]*", step_id) is not None
            )
            valid_response_step_id = kind == "respond" and step_id == "respond"
            if (
                not isinstance(step_id, str)
                or len(step_id) > 32
                or not (valid_tool_step_id or valid_response_step_id)
            ):
                raise ResumeContractError("RESUME_PLAN_STEP_ID_INVALID")
            if step_id in seen_ids:
                raise ResumeContractError("RESUME_PLAN_DUPLICATE_STEP")
            purpose = raw["purpose"]
            if not isinstance(purpose, str) or not 1 <= len(purpose.strip()) <= 500:
                raise ResumeContractError("RESUME_PLAN_STEP_TEXT_INVALID")
            if not isinstance(raw["arguments"], dict):
                raise ResumeContractError("RESUME_PLAN_ARGUMENTS_INVALID")
            raw_dependencies = raw["depends_on"]
            if (
                not isinstance(raw_dependencies, list)
                or len(raw_dependencies) > 11
                or any(
                    not isinstance(item, str) or len(item) > 32
                    for item in raw_dependencies
                )
                or len(set(raw_dependencies)) != len(raw_dependencies)
            ):
                raise ResumeContractError("RESUME_PLAN_DEPENDENCY_INVALID")
            dependencies = tuple(raw_dependencies)
            if any(
                dependency not in seen_ids - {step_id}
                for dependency in dependencies
            ):
                raise ResumeContractError("RESUME_PLAN_DEPENDENCY_INVALID")
            seen_ids.add(step_id)
            if not isinstance(raw["approval_required"], bool):
                raise ResumeContractError("RESUME_PLAN_APPROVAL_FLAG_INVALID")
            if not isinstance(raw["bindings"], list) or len(raw["bindings"]) > 20:
                raise ResumeContractError("RESUME_PLAN_BINDINGS_INVALID")
            tool = None
            if kind == "tool":
                if (
                    not isinstance(raw["tool_id"], str)
                    or not isinstance(raw["tool_version"], str)
                ):
                    raise ResumeContractError("RESUME_PLAN_TOOL_REFERENCE_INVALID")
                tool = available.get(raw["tool_id"])
                if tool is None or tool.version != raw["tool_version"]:
                    raise ResumeContractError("RESUME_TOOL_NOT_CURRENTLY_AUTHORIZED")
                if tool.risk_level.value != raw["risk_level"]:
                    raise ResumeContractError("RESUME_TOOL_RISK_CHANGED")
                Draft202012Validator(tool.input_schema).validate(raw["arguments"])
                if (
                    tool.approval_required
                    or tool.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
                ) and raw["approval_required"] is not True:
                    raise ResumeContractError("RESUME_APPROVAL_REQUIREMENT_CHANGED")
                if raw["approval_required"] is True:
                    raise ResumeContractError("RESUME_APPROVAL_GATE_REQUIRED")
            elif kind == "respond":
                if (
                    raw["tool_id"] is not None
                    or raw["tool_version"] is not None
                    or raw["arguments"]
                    or raw["bindings"]
                    or raw["risk_level"] != RiskLevel.LOW.value
                    or raw["approval_required"] is not False
                ):
                    raise ResumeContractError("RESUME_RESPOND_STEP_INVALID")
            else:
                raise ResumeContractError("RESUME_STEP_KIND_INVALID")
            bindings_list: list[ArgumentBinding] = []
            binding_targets: set[str] = set()
            for item in raw["bindings"]:
                if not isinstance(item, dict) or set(item) != {
                    "target_pointer", "source_step_id", "source_pointer"
                }:
                    raise ResumeContractError("RESUME_BINDING_INVALID")
                source_step_id = item["source_step_id"]
                target_pointer = item["target_pointer"]
                source_pointer = item["source_pointer"]
                if (
                    not isinstance(source_step_id, str)
                    or not isinstance(target_pointer, str)
                    or not isinstance(source_pointer, str)
                    or not 1 <= len(target_pointer) <= 512
                    or not 1 <= len(source_pointer) <= 512
                ):
                    raise ResumeContractError("RESUME_BINDING_INVALID")
                if (
                    source_step_id not in dependencies
                    or source_step_id not in prior_tool_steps
                ):
                    raise ResumeContractError("RESUME_BINDING_SOURCE_INVALID")
                if target_pointer in binding_targets:
                    raise ResumeContractError("RESUME_BINDING_TARGET_DUPLICATE")
                parse_json_pointer(source_pointer)
                get_json_pointer(raw["arguments"], target_pointer)
                binding_targets.add(target_pointer)
                bindings_list.append(
                    ArgumentBinding(
                        target_pointer=target_pointer,
                        source_step_id=source_step_id,
                        source_pointer=source_pointer,
                    )
                )
            steps.append(
                PlannedStep(
                    step_id=step_id,
                    kind=kind,
                    purpose=purpose,
                    arguments=raw["arguments"],
                    depends_on=dependencies,
                    tool=tool,
                    risk_level=RiskLevel(raw["risk_level"]),
                    approval_required=raw["approval_required"],
                    bindings=tuple(bindings_list),
                )
            )
            if kind == "tool":
                prior_tool_steps.add(step_id)
        plan = ExecutionPlan(
            plan_id=plan_id,
            goal=raw_plan["goal"],
            steps=tuple(steps),
            final_response_instructions=raw_plan["final_response_instructions"],
        )
    except ResumeContractError:
        raise
    except Exception as exc:
        raise ResumeContractError("RESUME_PLAN_INVALID") from exc

    completed_results: dict[str, ToolExecutionResult] = {}
    ordered_tool_steps = [step.step_id for step in plan.steps if step.kind == "tool"]
    restored_completed_ids = [record.step_id for record in envelope.completed_steps]
    plan_step_ids = {step.step_id for step in plan.steps}
    if (
        len(restored_completed_ids) != len(set(restored_completed_ids))
        or any(step_id not in plan_step_ids for step_id in restored_completed_ids)
    ):
        raise ResumeContractError("RESUME_COMPLETED_STEP_INVALID")
    if restored_completed_ids != ordered_tool_steps[:len(envelope.completed_steps)]:
        raise ResumeContractError("RESUME_COMPLETED_STEP_ORDER_INVALID")
    for record in envelope.completed_steps:
        try:
            result = ToolExecutionResult.model_validate(record.result)
        except Exception as exc:
            raise ResumeContractError("RESUME_COMPLETED_RESULT_INVALID") from exc
        if result.status != ExecutionStatus.SUCCEEDED or result.result is None:
            raise ResumeContractError("RESUME_ONLY_SUCCESSFUL_STEP_RESULTS_ALLOWED")
        if result.request_id != request_id:
            raise ResumeContractError("RESUME_RESULT_REQUEST_SCOPE_MISMATCH")
        step = next(item for item in plan.steps if item.step_id == record.step_id)
        if step.tool is None:
            raise ResumeContractError("RESUME_COMPLETED_STEP_INVALID")
        if step.tool.output_schema:
            try:
                Draft202012Validator(step.tool.output_schema).validate(result.result)
            except ValidationError as exc:
                raise ResumeContractError("RESUME_COMPLETED_RESULT_SCHEMA_INVALID") from exc
        completed_results[record.step_id] = result
    return plan, completed_results
