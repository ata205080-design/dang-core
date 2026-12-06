from uuid import uuid4

import pytest

from dang.core.harness import HarnessSnapshot, HarnessState
from dang.core.harness_persistence import (
    HarnessPersistenceError,
    SupabaseHarnessCheckpointStore,
)


class PersistenceFake:
    def __init__(self, *, run_id, steps=None, save_result=True):
        self.run_id = run_id
        self.steps = list(steps or [])
        self.save_result = save_result
        self.saved = []

    async def get_run_resume_state(self, *, organization_id, run_id):
        if run_id != self.run_id:
            return None
        return {"run_id": str(run_id), "steps": list(self.steps)}

    async def record_run_step(self, **kwargs):
        self.saved.append(kwargs)
        if not self.save_result:
            return False
        self.steps.append({
            "step_index": kwargs["step_index"],
            "step_type": kwargs["step_type"],
            "status": kwargs["status"],
            "input_snapshot": kwargs["input_snapshot"],
            "output_snapshot": kwargs["output_snapshot"],
        })
        return True


def make_snapshot(*, checkpoint=None, version=2):
    return HarnessSnapshot(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        state=HarnessState.RUNNING,
        version=version,
        checkpoint={} if checkpoint is None else checkpoint,
    )


@pytest.mark.asyncio
async def test_checkpoint_round_trip_uses_append_only_run_step_and_lease_token():
    snapshot = make_snapshot(checkpoint={"cursor": 3, "completed": ["lookup"]})
    lease_token = uuid4()
    persistence = PersistenceFake(run_id=snapshot.run_id)
    store = SupabaseHarnessCheckpointStore(persistence)

    saved = await store.save(snapshot, lease_token=lease_token)
    restored = await store.load_latest(
        organization_id=snapshot.organization_id,
        run_id=snapshot.run_id,
    )

    assert saved is snapshot
    assert restored == snapshot
    assert persistence.saved[0]["step_index"] == 0
    assert persistence.saved[0]["step_type"] == "harness.checkpoint.v1"
    assert persistence.saved[0]["status"] == "succeeded"
    assert persistence.saved[0]["lease_token"] == lease_token
    assert persistence.saved[0]["output_snapshot"]["snapshot"]["version"] == 2


@pytest.mark.asyncio
async def test_checkpoint_appends_after_existing_tool_steps():
    snapshot = make_snapshot()
    existing = [
        {"step_index": 0, "step_type": "tool_execution", "status": "succeeded"}
    ]
    persistence = PersistenceFake(run_id=snapshot.run_id, steps=existing)
    await SupabaseHarnessCheckpointStore(persistence).save(
        snapshot, lease_token=uuid4()
    )
    assert persistence.saved[0]["step_index"] == 1


@pytest.mark.asyncio
async def test_checkpoint_restore_returns_none_when_no_checkpoint_exists():
    snapshot = make_snapshot()
    persistence = PersistenceFake(
        run_id=snapshot.run_id,
        steps=[{"step_index": 0, "step_type": "tool_execution", "status": "succeeded"}],
    )
    restored = await SupabaseHarnessCheckpointStore(persistence).load_latest(
        organization_id=snapshot.organization_id,
        run_id=snapshot.run_id,
    )
    assert restored is None


@pytest.mark.asyncio
async def test_checkpoint_store_rejects_missing_run_and_invalid_lease():
    snapshot = make_snapshot()
    store = SupabaseHarnessCheckpointStore(
        PersistenceFake(run_id=uuid4())
    )
    with pytest.raises(HarnessPersistenceError, match="RUN_NOT_FOUND"):
        await store.save(snapshot, lease_token=uuid4())
    with pytest.raises(HarnessPersistenceError, match="ACTIVE_LEASE_REQUIRED"):
        await store.save(snapshot, lease_token="not-a-uuid")


@pytest.mark.asyncio
async def test_checkpoint_store_rejects_write_when_database_returns_false():
    snapshot = make_snapshot()
    store = SupabaseHarnessCheckpointStore(
        PersistenceFake(run_id=snapshot.run_id, save_result=False)
    )
    with pytest.raises(HarnessPersistenceError, match="WRITE_REJECTED"):
        await store.save(snapshot, lease_token=uuid4())


@pytest.mark.asyncio
async def test_checkpoint_store_rejects_secret_fields_and_oversized_payloads():
    secret_snapshot = make_snapshot(checkpoint={"nested": {"api_key": "do-not-save"}})
    store = SupabaseHarnessCheckpointStore(
        PersistenceFake(run_id=secret_snapshot.run_id)
    )
    with pytest.raises(HarnessPersistenceError, match="SECRET_FIELD"):
        await store.save(secret_snapshot, lease_token=uuid4())

    large_snapshot = make_snapshot(checkpoint={"data": "x" * (49 * 1024)})
    large_store = SupabaseHarnessCheckpointStore(
        PersistenceFake(run_id=large_snapshot.run_id)
    )
    with pytest.raises(HarnessPersistenceError, match="TOO_LARGE"):
        await large_store.save(large_snapshot, lease_token=uuid4())


@pytest.mark.parametrize(
    "secret_key",
    ["private_key", "signing_key", "privateKey", "signingKey", "apiKey", "jwt", "bearer"],
)
@pytest.mark.asyncio
async def test_checkpoint_store_rejects_additional_credential_fields(secret_key):
    snapshot = make_snapshot(checkpoint={"nested": {secret_key: "must-not-persist"}})
    store = SupabaseHarnessCheckpointStore(
        PersistenceFake(run_id=snapshot.run_id)
    )

    with pytest.raises(HarnessPersistenceError, match="SECRET_FIELD"):
        await store.save(snapshot, lease_token=uuid4())


@pytest.mark.asyncio
async def test_restore_fails_closed_on_corrupt_latest_checkpoint():
    snapshot = make_snapshot()
    persistence = PersistenceFake(
        run_id=snapshot.run_id,
        steps=[{
            "step_index": 0,
            "step_type": "harness.checkpoint.v1",
            "status": "succeeded",
            "output_snapshot": {"schema_version": 99, "snapshot": {}},
        }],
    )
    with pytest.raises(HarnessPersistenceError, match="SCHEMA_UNSUPPORTED"):
        await SupabaseHarnessCheckpointStore(persistence).load_latest(
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )


@pytest.mark.asyncio
async def test_restore_rejects_cross_tenant_snapshot():
    snapshot = make_snapshot()
    other_org = uuid4()
    raw = snapshot.model_dump(mode="json")
    raw["organization_id"] = str(other_org)
    persistence = PersistenceFake(
        run_id=snapshot.run_id,
        steps=[{
            "step_index": 0,
            "step_type": "harness.checkpoint.v1",
            "status": "succeeded",
            "output_snapshot": {"schema_version": 1, "snapshot": raw},
        }],
    )
    with pytest.raises(HarnessPersistenceError, match="TENANT_OR_RUN_MISMATCH"):
        await SupabaseHarnessCheckpointStore(persistence).load_latest(
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )


@pytest.mark.asyncio
async def test_restore_does_not_fall_back_when_latest_checkpoint_is_uncommitted():
    snapshot = make_snapshot()
    raw = snapshot.model_dump(mode="json")
    persistence = PersistenceFake(
        run_id=snapshot.run_id,
        steps=[
            {
                "step_index": 0,
                "step_type": "harness.checkpoint.v1",
                "status": "succeeded",
                "output_snapshot": {"schema_version": 1, "snapshot": raw},
            },
            {
                "step_index": 1,
                "step_type": "harness.checkpoint.v1",
                "status": "running",
                "output_snapshot": {"schema_version": 1, "snapshot": raw},
            },
        ],
    )
    with pytest.raises(HarnessPersistenceError, match="NOT_COMMITTED"):
        await SupabaseHarnessCheckpointStore(persistence).load_latest(
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )


@pytest.mark.asyncio
async def test_checkpoint_store_rejects_stale_snapshot_versions():
    snapshot = make_snapshot(version=5)
    persistence = PersistenceFake(run_id=snapshot.run_id)
    store = SupabaseHarnessCheckpointStore(persistence)
    await store.save(snapshot, lease_token=uuid4())

    stale = snapshot.model_copy(update={"version": 4})
    with pytest.raises(HarnessPersistenceError, match="VERSION_STALE"):
        await store.save(stale, lease_token=uuid4())

    assert len(persistence.saved) == 1


@pytest.mark.asyncio
async def test_checkpoint_store_rejects_boolean_step_indexes():
    snapshot = make_snapshot()
    persistence = PersistenceFake(
        run_id=snapshot.run_id,
        steps=[{"step_index": False, "step_type": "tool_execution", "status": "succeeded"}],
    )
    with pytest.raises(HarnessPersistenceError, match="RUN_STEPS_NOT_CONTIGUOUS"):
        await SupabaseHarnessCheckpointStore(persistence).load_latest(
            organization_id=snapshot.organization_id,
            run_id=snapshot.run_id,
        )
