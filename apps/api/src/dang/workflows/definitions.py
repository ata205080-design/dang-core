from __future__ import annotations

import hashlib
import heapq
import json
import re
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


WorkflowNodeKind = Literal[
    "condition", "transform", "agent.run", "tool.execute", "wait", "terminal"
]
WorkflowTriggerKind = Literal["manual", "event"]
WorkflowRiskLevel = Literal["low", "medium", "high", "critical"]

_NODE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")
_WORKFLOW_KEY = re.compile(r"^[a-z][a-z0-9_.-]{1,95}$")
_BLOCKED_CONFIG_KEYS = frozenset(
    {
        "code", "script", "python", "shell", "command", "sql", "query",
        "password", "secret", "token", "credential", "credential_ref",
        "authorization", "access_token", "api_key", "url", "webhook_url",
        "eval", "exec", "expression", "http_url", "endpoint",
    }
)
_CONFIG_KEYS: dict[str, frozenset[str]] = {
    "condition": frozenset({"operator", "left", "right"}),
    "transform": frozenset({"mapping"}),
    "agent.run": frozenset({"agent_key", "input_mapping"}),
    "tool.execute": frozenset({"tool_id", "input_mapping"}),
    "wait": frozenset({"delay_seconds"}),
    "terminal": frozenset({"outcome"}),
}
_CONDITION_OPERATORS = frozenset(
    {"eq", "ne", "gt", "gte", "lt", "lte", "contains", "exists"}
)
_REFERENCE_PATH = re.compile(
    r"^(?:input|steps\.[A-Za-z][A-Za-z0-9_-]{0,47})(?:\.[A-Za-z0-9_-]{1,64})*$"
)


def _validate_reference_syntax(value: Any) -> None:
    if isinstance(value, dict):
        if "$ref" in value:
            if set(value) != {"$ref"} or not isinstance(value["$ref"], str):
                raise ValueError("Workflow references must use a single $ref string")
            if not _REFERENCE_PATH.fullmatch(value["$ref"]):
                raise ValueError("Workflow reference path is invalid")
            return
        for child in value.values():
            _validate_reference_syntax(child)
    elif isinstance(value, list):
        for child in value:
            _validate_reference_syntax(child)


def _step_reference_ids(value: Any):
    if isinstance(value, dict):
        if "$ref" in value and set(value) == {"$ref"}:
            reference = value["$ref"]
            if isinstance(reference, str) and reference.startswith("steps."):
                yield reference.split(".", 2)[1]
            return
        for child in value.values():
            yield from _step_reference_ids(child)
    elif isinstance(value, list):
        for child in value:
            yield from _step_reference_ids(child)


class WorkflowDefinitionError(ValueError):
    """Raised when a workflow definition is invalid or unsafe."""


def _validate_json_value(value: Any, *, depth: int = 0) -> None:
    if depth > 8:
        raise ValueError("Workflow config nesting exceeds the limit")
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and len(value) > 2048:
            raise ValueError("Workflow config string exceeds the limit")
        if isinstance(value, int) and not isinstance(value, bool) and abs(value) > 2**53 - 1:
            raise ValueError("Workflow config integer is out of range")
        return
    if isinstance(value, float):
        raise ValueError("Workflow config does not accept floating point values")
    if isinstance(value, list):
        if len(value) > 100:
            raise ValueError("Workflow config list exceeds the limit")
        for item in value:
            _validate_json_value(item, depth=depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("Workflow config object exceeds the limit")
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 96:
                raise ValueError("Workflow config keys must be short strings")
            normalized = key.strip().lower()
            if normalized in _BLOCKED_CONFIG_KEYS or any(
                marker in normalized for marker in ("secret", "password", "credential", "token")
            ):
                raise ValueError("Workflow config contains a forbidden executable or secret field")
            _validate_json_value(item, depth=depth + 1)
        return
    raise ValueError("Workflow config must contain finite JSON-compatible values")


class WorkflowNode(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    node_id: str = Field(min_length=1, max_length=48)
    kind: WorkflowNodeKind
    depends_on: tuple[str, ...] = Field(default_factory=tuple, max_length=50)
    run_if: bool | dict[str, str] | None = None
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("node_id")
    @classmethod
    def validate_node_id(cls, value: str) -> str:
        if not _NODE_ID.fullmatch(value):
            raise ValueError("Workflow node ID is invalid")
        return value

    @field_validator("depends_on")
    @classmethod
    def validate_dependencies(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("Workflow node dependencies must be unique")
        if any(not _NODE_ID.fullmatch(item) for item in value):
            raise ValueError("Workflow dependency ID is invalid")
        return value

    @field_validator("run_if", mode="before")
    @classmethod
    def validate_run_if(cls, value: Any) -> Any:
        if value is None or isinstance(value, bool):
            return value
        if not isinstance(value, dict) or set(value) != {"$ref"}:
            raise ValueError("Workflow run_if must be a boolean or a safe reference")
        _validate_reference_syntax(value)
        return value

    @field_validator("config")
    @classmethod
    def validate_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        _validate_json_value(value)
        _validate_reference_syntax(value)
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
        if len(encoded.encode("utf-8")) > 8192:
            raise ValueError("Workflow node config exceeds 8 KiB")
        return value

    @model_validator(mode="after")
    def validate_kind_config(self) -> "WorkflowNode":
        allowed = _CONFIG_KEYS[self.kind]
        unknown = set(self.config) - allowed
        if unknown:
            raise ValueError(f"Unsupported config keys for {self.kind}: {sorted(unknown)}")

        required: dict[str, frozenset[str]] = {
            "condition": frozenset({"operator", "left"}),
            "transform": frozenset({"mapping"}),
            "agent.run": frozenset({"agent_key"}),
            "tool.execute": frozenset({"tool_id"}),
            "wait": frozenset({"delay_seconds"}),
            "terminal": frozenset({"outcome"}),
        }
        missing = required[self.kind] - set(self.config)
        if missing:
            raise ValueError(f"Missing config keys for {self.kind}: {sorted(missing)}")

        if self.kind == "condition":
            if self.config["operator"] not in _CONDITION_OPERATORS:
                raise ValueError("Condition operator is not allowlisted")
            if self.config["operator"] != "exists" and "right" not in self.config:
                raise ValueError("Condition operator requires a right operand")
        elif self.kind in {"agent.run", "tool.execute"}:
            ref_key = "agent_key" if self.kind == "agent.run" else "tool_id"
            ref = self.config[ref_key]
            if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", ref):
                raise ValueError(f"{ref_key} must be a stable registered identifier")
            input_mapping = self.config.get("input_mapping")
            if not isinstance(input_mapping, dict) or not input_mapping:
                raise ValueError(f"{self.kind} requires a bounded input_mapping object")
            allowed_mapping_keys = (
                {"message", "language", "data_classification", "conversation_context"}
                if self.kind == "agent.run"
                else {"arguments", "tool_version"}
            )
            if set(input_mapping) - allowed_mapping_keys:
                raise ValueError(f"{self.kind} input_mapping contains unsupported keys")
            required_mapping_keys = (
                {"message"} if self.kind == "agent.run" else {"arguments", "tool_version"}
            )
            if required_mapping_keys - set(input_mapping):
                raise ValueError(f"{self.kind} input_mapping is missing required keys")
            if self.kind == "agent.run" and not (
                isinstance(input_mapping["message"], str)
                or (
                    isinstance(input_mapping["message"], dict)
                    and set(input_mapping["message"]) == {"$ref"}
                )
            ):
                raise ValueError("agent.run message must be a string or a safe reference")
            if self.kind == "tool.execute" and not isinstance(
                input_mapping["tool_version"], (str, dict)
            ):
                raise ValueError("tool.execute tool_version must be a string or safe reference")
            if self.kind == "tool.execute" and not isinstance(
                input_mapping["arguments"], (dict,)
            ):
                raise ValueError("tool.execute arguments must be an object or reference")
        elif self.kind == "transform":
            mapping = self.config["mapping"]
            if not isinstance(mapping, dict) or not mapping or len(mapping) > 32:
                raise ValueError("Transform mapping must be a non-empty bounded object")
            if any(not isinstance(key, str) or not key for key in mapping):
                raise ValueError("Transform mapping keys must be non-empty strings")
        elif self.kind == "wait":
            delay = self.config["delay_seconds"]
            if isinstance(delay, bool) or not isinstance(delay, int) or not 1 <= delay <= 86400:
                raise ValueError("Wait delay must be between 1 and 86400 seconds")
        elif self.kind == "terminal" and self.config["outcome"] not in {"success", "failure"}:
            raise ValueError("Terminal outcome must be success or failure")
        return self


class WorkflowDefinition(BaseModel):
    """Immutable, bounded DAG definition; persistence and execution live elsewhere."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    workflow_key: str = Field(min_length=2, max_length=96)
    display_name: str = Field(min_length=1, max_length=120)
    version: int = Field(default=1, ge=1, le=2_147_483_647, strict=True)
    trigger: WorkflowTriggerKind
    risk_level: WorkflowRiskLevel = "low"
    required_roles: tuple[Literal["owner", "admin", "manager", "operator"], ...] = Field(
        default=("owner", "admin"), min_length=1, max_length=4
    )
    nodes: tuple[WorkflowNode, ...] = Field(min_length=2, max_length=50)

    @field_validator("workflow_key")
    @classmethod
    def validate_workflow_key(cls, value: str) -> str:
        if not _WORKFLOW_KEY.fullmatch(value):
            raise ValueError("Workflow key is invalid")
        return value

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Workflow display name cannot be blank")
        return value.strip()

    @field_validator("required_roles")
    @classmethod
    def validate_roles(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(set(value)) != len(value):
            raise ValueError("Workflow roles must be non-empty and unique")
        return value

    @model_validator(mode="after")
    def validate_graph(self) -> "WorkflowDefinition":
        nodes = {node.node_id: node for node in self.nodes}
        if len(nodes) != len(self.nodes):
            raise ValueError("Workflow node IDs must be unique")

        outgoing: dict[str, set[str]] = defaultdict(set)
        indegree = {node_id: 0 for node_id in nodes}
        edge_count = 0
        for node in self.nodes:
            if node.node_id in node.depends_on:
                raise ValueError("Workflow node cannot depend on itself")
            for dependency in node.depends_on:
                if dependency not in nodes:
                    raise ValueError(f"Workflow dependency does not exist: {dependency}")
                outgoing[dependency].add(node.node_id)
                indegree[node.node_id] += 1
                edge_count += 1
        if edge_count > 200:
            raise ValueError("Workflow graph exceeds 200 dependency edges")

        if any(node.kind == "terminal" and outgoing[node.node_id] for node in self.nodes):
            raise ValueError("Terminal nodes cannot have dependants")

        roots = sorted(node_id for node_id, degree in indegree.items() if degree == 0)
        if len(roots) != 1:
            raise ValueError("Workflow graph must have exactly one entry node")

        terminal_ids = {node.node_id for node in self.nodes if node.kind == "terminal"}
        if not terminal_ids:
            raise ValueError("Workflow graph must include a terminal node")

        ready = list(roots)
        heapq.heapify(ready)
        visited: list[str] = []
        while ready:
            current = heapq.heappop(ready)
            visited.append(current)
            for child in sorted(outgoing[current]):
                indegree[child] -= 1
                if indegree[child] == 0:
                    heapq.heappush(ready, child)

        if len(visited) != len(nodes):
            raise ValueError("Workflow graph contains a cycle or unreachable component")
        if not terminal_ids.intersection(visited):
            raise ValueError("Workflow terminal node is unreachable")
        if any(
            not outgoing[node_id] and nodes[node_id].kind != "terminal"
            for node_id in nodes
        ):
            raise ValueError("Every workflow branch must end at a terminal node")

        ancestors: dict[str, set[str]] = {}
        for node_id in visited:
            ancestor_ids: set[str] = set()
            for dependency in nodes[node_id].depends_on:
                ancestor_ids.add(dependency)
                ancestor_ids.update(ancestors[dependency])
            ancestors[node_id] = ancestor_ids
            reference_source = {
                "config": nodes[node_id].config,
                "run_if": nodes[node_id].run_if,
            }
            for reference_id in _step_reference_ids(reference_source):
                if reference_id not in ancestor_ids:
                    raise ValueError(
                        "Workflow step references must target a dependency ancestor"
                    )
        return self

    def topological_order(self) -> tuple[str, ...]:
        """Return a stable lexical topological order for deterministic scheduling."""
        nodes = {node.node_id: node for node in self.nodes}
        indegree = {node_id: len(node.depends_on) for node_id, node in nodes.items()}
        outgoing: dict[str, list[str]] = defaultdict(list)
        for node in self.nodes:
            for dependency in node.depends_on:
                outgoing[dependency].append(node.node_id)
        ready = [node_id for node_id, degree in indegree.items() if degree == 0]
        heapq.heapify(ready)
        ordered: list[str] = []
        while ready:
            current = heapq.heappop(ready)
            ordered.append(current)
            for child in sorted(outgoing[current]):
                indegree[child] -= 1
                if indegree[child] == 0:
                    heapq.heappush(ready, child)
        if len(ordered) != len(nodes):
            raise WorkflowDefinitionError("Workflow graph is cyclic")
        return tuple(ordered)

    def canonical_json(self) -> str:
        payload = self.model_dump(mode="json")
        nodes_by_id = {node["node_id"]: node for node in payload["nodes"]}
        canonical_nodes = []
        for node_id in self.topological_order():
            node = dict(nodes_by_id[node_id])
            node["depends_on"] = sorted(node["depends_on"])
            canonical_nodes.append(node)
        payload["nodes"] = canonical_nodes
        payload["required_roles"] = sorted(payload["required_roles"])
        return json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def definition_digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def validate_workflow_definition(payload: dict[str, Any]) -> WorkflowDefinition:
    """Parse and validate untrusted definition JSON without executing any content."""
    try:
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WorkflowDefinitionError("Workflow definition must be finite JSON") from exc
    if len(encoded) > 65_536:
        raise WorkflowDefinitionError("Workflow definition exceeds 64 KiB")
    try:
        return WorkflowDefinition.model_validate(payload)
    except Exception as exc:
        raise WorkflowDefinitionError(str(exc)) from exc


__all__ = [
    "WorkflowDefinition",
    "WorkflowDefinitionError",
    "WorkflowNode",
    "validate_workflow_definition",
]
