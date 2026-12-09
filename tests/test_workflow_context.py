from __future__ import annotations

from uuid import uuid4

import pytest

from dang.workflows.context import WorkflowContextCodec, WorkflowContextError
from dang.workflows.engine import WorkflowEngine
from dang.workflows.persistence import SupabaseWorkflowRepository

ENC1, ENC2, COMMITMENT = b"a" * 32, b"b" * 32, b"c" * 32
SCOPE = ("input", "tenant", "idempotency")
DATA = {"message": "سفارش", "units": 12}


def codec(active="old", keys=None):
    return WorkflowContextCodec(
        active_key_id=active, keys=keys or {"old": ENC1}, commitment_key=COMMITMENT
    )


def test_rotation_preserves_reads_and_idempotency_commitment():
    digest, old = codec().seal(DATA, scope=SCOPE)
    rotated = codec("new", {"old": ENC1, "new": ENC2})
    second_digest, new = rotated.seal({"units": 12, "message": "سفارش"}, scope=SCOPE)
    assert digest == second_digest
    assert old != new
    assert codec().seal(DATA, scope=SCOPE)[1] != old
    assert rotated.open(old, commitment=digest, scope=SCOPE) == DATA
    assert rotated.open(new, commitment=digest, scope=SCOPE) == DATA
    assert codec().seal({"units": 13}, scope=SCOPE)[0] != digest


def test_rejects_tampering_wrong_key_wrong_scope_and_missing_key():
    digest, envelope = codec().seal(DATA, scope=SCOPE)
    version, key, token = envelope.split(".")
    first = "A" if token[0] != "A" else "B"
    corrupt = ".".join((version, key, first + token[1:]))
    for reader, sealed, expected, scope in (
        (codec(), corrupt, digest, SCOPE),
        (codec(), envelope, "f" * 64, SCOPE),
        (codec(), envelope, digest, ("input", "another-tenant", "idempotency")),
        (codec(), envelope, digest, ("input", "tenant", "another-run")),
        (codec("new", {"new": ENC2}), envelope, digest, SCOPE),
        (codec("old", {"old": ENC2}), envelope, digest, SCOPE),
    ):
        with pytest.raises(WorkflowContextError, match="^WORKFLOW_CONTEXT_UNAVAILABLE$"):
            reader.open(sealed, commitment=expected, scope=scope)


@pytest.mark.parametrize("data", [
    {"rows": ["z" * 9_000, "a" * 9_000]}, {"value": float("inf")}, {"bad": (1, 2)},
    {1: "not a JSON key"}, {"value": "\ud800"}, {"value": [1] * 257},
])
def test_rejects_unbounded_or_non_json_context(data):
    with pytest.raises(WorkflowContextError):
        codec().seal(data, scope=SCOPE)


class RpcHarness:
    def __init__(self):
        self.run_id = uuid4()
        self.input = {}
        self.output = {}
        self.calls = []

    async def rpc(self, fn, params):
        self.calls.append((fn, params))
        if fn == "create_workflow_run_with_context":
            self.input = {
                "run_key": params["p_idempotency_key_hash"],
                "commitment": params["p_trigger_context_digest"],
                "envelope": params["p_input_envelope"],
            }
            return str(self.run_id)
        if fn == "complete_workflow_step_with_context":
            self.output = {
                "generation": params["p_lease_generation"],
                "commitment": params["p_output_digest"],
                "envelope": params["p_output_envelope"],
            }
            return {fn: "running"}
        if fn == "read_workflow_context":
            return self.input if params["p_node_id"] is None else self.output
        raise AssertionError(fn)


def admission(org):
    return dict(
        organization_id=org, workflow_registry_id=uuid4(), definition_version_id=uuid4(),
        trigger_kind="manual", trigger_ref=None, actor_user_id=uuid4(), idempotency_key="test-key",
        input_data=DATA,
    )


async def test_context_roundtrip_after_engine_restart_via_existing_repository():
    rpc = RpcHarness()
    org = uuid4()
    engine = WorkflowEngine(SupabaseWorkflowRepository(rpc), context_codec=codec())
    args = admission(org)
    assert await engine.start_run(**args) == rpc.run_id
    await engine.start_run(**args)
    assert rpc.calls[0][1]["p_trigger_fingerprint"] == rpc.calls[1][1]["p_trigger_fingerprint"]
    assert rpc.calls[0][1]["p_input_envelope"] != rpc.calls[1][1]["p_input_envelope"]
    assert "سفارش" not in repr(rpc.calls)
    assert await engine.complete_step(
        organization_id=org, workflow_run_id=rpc.run_id, node_id="transform",
        lease_token=uuid4(), lease_generation=3, status="completed", output_data={"found": True}
    ) == "running"

    restarted = WorkflowEngine(
        SupabaseWorkflowRepository(rpc), context_codec=codec("new", {"old": ENC1, "new": ENC2})
    )
    assert await restarted.load_context(organization_id=org, workflow_run_id=rpc.run_id) == DATA
    assert await restarted.load_context(
        organization_id=org, workflow_run_id=rpc.run_id, node_id="transform"
    ) == {"found": True}
    rpc.output["generation"] = 4
    with pytest.raises(WorkflowContextError, match="UNAVAILABLE"):
        await restarted.load_context(organization_id=org, workflow_run_id=rpc.run_id, node_id="transform")


async def test_disabled_gate_never_calls_database():
    rpc = RpcHarness()
    engine = WorkflowEngine(SupabaseWorkflowRepository(rpc))
    with pytest.raises(WorkflowContextError, match="DISABLED"):
        await engine.start_run(**admission(uuid4()))
    assert not rpc.calls
