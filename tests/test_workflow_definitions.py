import copy

import pytest

from dang.workflows.definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)


def valid_definition():
    return {
        "schema_version": 1,
        "workflow_key": "order.follow_up",
        "display_name": "Order follow up",
        "trigger": "manual",
        "risk_level": "low",
        "required_roles": ["owner", "admin"],
        "nodes": [
            {"node_id": "start", "kind": "transform", "config": {"mapping": {"status": "new"}}},
            {
                "node_id": "check",
                "kind": "condition",
                "depends_on": ["start"],
                "config": {"operator": "eq", "left": "status", "right": "new"},
            },
            {
                "node_id": "done",
                "kind": "terminal",
                "depends_on": ["check"],
                "config": {"outcome": "success"},
            },
        ],
    }


def test_definition_has_stable_topological_order_and_digest():
    first = validate_workflow_definition(valid_definition())
    reordered = valid_definition()
    reordered["nodes"] = list(reversed(reordered["nodes"]))
    second = validate_workflow_definition(reordered)

    assert first.topological_order() == ("start", "check", "done")
    assert second.topological_order() == first.topological_order()
    assert second.definition_digest() == first.definition_digest()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data["nodes"].append(copy.deepcopy(data["nodes"][0])),
        lambda data: data["nodes"][1].update(depends_on=["missing"]),
        lambda data: data["nodes"][0].update(depends_on=["done"]),
        lambda data: data["nodes"][1].update(depends_on=["done"]),
        lambda data: data["nodes"][0].update(config={"mapping": {"x": "y"}, "python": "print(1)"}),
        lambda data: data["nodes"][0].update(config={"mapping": {"x": "y"}, "api_key": "secret"}),
        lambda data: data["nodes"][2].update(config={"outcome": "success", "sql": "select 1"}),
        lambda data: data["nodes"][0].update(config={"mapping": {"expression": "unsafe"}}),
        lambda data: data["nodes"][0].update(kind="http"),
        lambda data: data["nodes"][1].update(config={"operator": "eval", "left": "x", "right": "y"}),
    ],
)
def test_invalid_or_unsafe_definitions_are_rejected(mutate):
    data = valid_definition()
    mutate(data)
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_wait_delay_is_bounded():
    data = valid_definition()
    data["nodes"][0] = {
        "node_id": "start",
        "kind": "wait",
        "config": {"delay_seconds": 86401},
    }
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_definition_rejects_multiple_entry_nodes():
    data = valid_definition()
    data["nodes"].append(
        {"node_id": "other", "kind": "terminal", "config": {"outcome": "success"}}
    )
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_definition_size_is_bounded():
    data = valid_definition()
    data["display_name"] = "x" * 70_000
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_terminal_node_cannot_have_dependants():
    data = valid_definition()
    data["nodes"].append(
        {
            "node_id": "after_terminal",
            "kind": "terminal",
            "depends_on": ["done"],
            "config": {"outcome": "success"},
        }
    )
    with pytest.raises(WorkflowDefinitionError, match="Terminal nodes"):
        validate_workflow_definition(data)


def test_definition_rejects_multiple_roots():
    data = valid_definition()
    data["nodes"].append(
        {
            "node_id": "second_root",
            "kind": "transform",
            "config": {"mapping": {"other": "value"}},
        }
    )
    with pytest.raises(WorkflowDefinitionError, match="exactly one entry"):
        validate_workflow_definition(data)



def test_definition_version_is_part_of_the_immutable_digest():
    first = valid_definition()
    first["version"] = 1
    second = valid_definition()
    second["version"] = 2

    assert (
        validate_workflow_definition(first).definition_digest()
        != validate_workflow_definition(second).definition_digest()
    )


def test_canonical_digest_ignores_dependency_and_role_order():
    first = valid_definition()
    first["nodes"] = [
        {"node_id": "start", "kind": "transform", "config": {"mapping": {"status": "new"}}},
        {"node_id": "left", "kind": "transform", "depends_on": ["start"], "config": {"mapping": {"a": 1}}},
        {"node_id": "right", "kind": "transform", "depends_on": ["start"], "config": {"mapping": {"b": 2}}},
        {"node_id": "done", "kind": "terminal", "depends_on": ["left", "right"], "config": {"outcome": "success"}},
    ]
    second = copy.deepcopy(first)
    second["nodes"] = list(reversed(second["nodes"]))
    second["nodes"][0]["depends_on"] = ["right", "left"]
    first["required_roles"] = ["owner", "admin"]
    second["required_roles"] = ["admin", "owner"]

    assert (
        validate_workflow_definition(first).definition_digest()
        == validate_workflow_definition(second).definition_digest()
    )



def test_definition_accepts_bounded_input_and_prior_step_references():
    data = valid_definition()
    data["nodes"][0]["config"]["mapping"] = {
        "status": {"$ref": "input.order.status"}
    }
    data["nodes"][1]["config"]["left"] = {"$ref": "steps.start.status"}

    definition = validate_workflow_definition(data)

    assert definition.nodes[0].config["mapping"]["status"]["$ref"] == "input.order.status"


@pytest.mark.parametrize(
    "reference",
    [
        "steps..status",
        "steps.start.",
        "steps.start.status.extra.",
        "steps.this_node_name_is_far_too_long_to_be_valid_12345678901234567890.status",
        "../secrets",
        "input..token",
    ],
)
def test_definition_rejects_malformed_or_unsafe_reference_paths(reference):
    data = valid_definition()
    data["nodes"][0]["config"]["mapping"] = {"status": {"$ref": reference}}

    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_definition_rejects_reference_objects_with_extra_keys():
    data = valid_definition()
    data["nodes"][0]["config"]["mapping"] = {
        "status": {"$ref": "input.order.status", "fallback": "private"}
    }

    with pytest.raises(WorkflowDefinitionError, match="single"):
        validate_workflow_definition(data)



@pytest.mark.parametrize(
    "kind,config",
    [
        (
            "agent.run",
            {
                "agent_key": "default",
                "input_mapping": {"message": {"$ref": "input.message"}},
            },
        ),
        (
            "tool.execute",
            {
                "tool_id": "inventory.update",
                "input_mapping": {
                    "tool_version": "1",
                    "arguments": {"sku": {"$ref": "input.order.sku"}},
                },
            },
        ),
    ],
)
def test_agent_and_tool_nodes_require_closed_typed_input_mappings(kind, config):
    data = valid_definition()
    data["nodes"] = [
        {"node_id": "start", "kind": kind, "config": config},
        {
            "node_id": "done",
            "kind": "terminal",
            "depends_on": ["start"],
            "config": {"outcome": "success"},
        },
    ]

    definition = validate_workflow_definition(data)

    assert definition.nodes[0].kind == kind


@pytest.mark.parametrize(
    "config",
    [
        {"agent_key": "default"},
        {
            "agent_key": "default",
            "input_mapping": {"message": "run", "shell": "unsafe"},
        },
        {
            "agent_key": "default",
            "input_mapping": {"message": {"$ref": "input.message", "fallback": "x"}},
        },
    ],
)
def test_agent_nodes_reject_incomplete_or_unsafe_input_mappings(config):
    data = valid_definition()
    data["nodes"] = [
        {"node_id": "start", "kind": "agent.run", "config": config},
        {
            "node_id": "done",
            "kind": "terminal",
            "depends_on": ["start"],
            "config": {"outcome": "success"},
        },
    ]

    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_step_reference_must_target_a_declared_dependency_ancestor():
    data = valid_definition()
    data["nodes"][1]["config"]["left"] = {"$ref": "steps.done.status"}

    with pytest.raises(WorkflowDefinitionError, match="dependency ancestor"):
        validate_workflow_definition(data)


def test_transitive_ancestor_reference_is_allowed():
    data = valid_definition()
    data["nodes"] = [
        {
            "node_id": "start",
            "kind": "transform",
            "config": {"mapping": {"status": "new"}},
        },
        {
            "node_id": "middle",
            "kind": "transform",
            "depends_on": ["start"],
            "config": {"mapping": {"normalized": {"$ref": "steps.start.status"}}},
        },
        {
            "node_id": "check",
            "kind": "condition",
            "depends_on": ["middle"],
            "config": {
                "operator": "eq",
                "left": {"$ref": "steps.start.status"},
                "right": "new",
            },
        },
        {
            "node_id": "done",
            "kind": "terminal",
            "depends_on": ["check"],
            "config": {"outcome": "success"},
        },
    ]

    assert validate_workflow_definition(data).topological_order() == (
        "start", "middle", "check", "done"
    )


def test_sibling_step_reference_is_rejected():
    data = valid_definition()
    data["nodes"] = [
        {
            "node_id": "start",
            "kind": "transform",
            "config": {"mapping": {"status": "new"}},
        },
        {
            "node_id": "left",
            "kind": "transform",
            "depends_on": ["start"],
            "config": {"mapping": {"left": "value"}},
        },
        {
            "node_id": "right",
            "kind": "transform",
            "depends_on": ["start"],
            "config": {"mapping": {"right": {"$ref": "steps.left.left"}}},
        },
        {
            "node_id": "done",
            "kind": "terminal",
            "depends_on": ["left", "right"],
            "config": {"outcome": "success"},
        },
    ]

    with pytest.raises(WorkflowDefinitionError, match="dependency ancestor"):
        validate_workflow_definition(data)


def test_every_branch_must_end_at_a_terminal_node():
    data = valid_definition()
    data["nodes"].append(
        {
            "node_id": "dangling",
            "kind": "transform",
            "depends_on": ["start"],
            "config": {"mapping": {"unused": "value"}},
        }
    )

    with pytest.raises(WorkflowDefinitionError, match="terminal node"):
        validate_workflow_definition(data)


def test_definition_version_rejects_boolean_values():
    data = valid_definition()
    data["version"] = True

    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)


def test_conditional_branch_run_if_must_reference_an_ancestor():
    data = valid_definition()
    data["nodes"] = [
        {
            "node_id": "start",
            "kind": "transform",
            "config": {"mapping": {"status": "paid"}},
        },
        {
            "node_id": "check",
            "kind": "condition",
            "depends_on": ["start"],
            "config": {
                "operator": "eq",
                "left": {"$ref": "steps.start.status"},
                "right": "paid",
            },
        },
        {
            "node_id": "paid_branch",
            "kind": "transform",
            "depends_on": ["check"],
            "run_if": {"$ref": "steps.check.matched"},
            "config": {"mapping": {"result": "paid"}},
        },
        {
            "node_id": "unpaid_branch",
            "kind": "transform",
            "depends_on": ["check"],
            "run_if": {"$ref": "steps.check.not_matched"},
            "config": {"mapping": {"result": "unpaid"}},
        },
        {
            "node_id": "done",
            "kind": "terminal",
            "depends_on": ["paid_branch", "unpaid_branch"],
            "config": {"outcome": "success"},
        },
    ]

    definition = validate_workflow_definition(data)
    assert definition.topological_order() == (
        "start", "check", "paid_branch", "unpaid_branch", "done"
    )


def test_run_if_rejects_forward_or_non_boolean_expression_shapes():
    data = valid_definition()
    data["nodes"][1]["run_if"] = {"$ref": "steps.done.outcome"}

    with pytest.raises(WorkflowDefinitionError, match="dependency ancestor"):
        validate_workflow_definition(data)

    data = valid_definition()
    data["nodes"][1]["run_if"] = "yes"
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(data)
