from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from dang.audit.events import AuditEvent
from dang.audit.logger import AuditEventWriter
from dang.integrations.supabase_rest import SupabaseRestClient


class AuditRepositoryFake:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.records: list[dict[str, object]] = []
        self.error = error

    async def insert_audit_event(self, record: dict[str, object]) -> None:
        if self.error is not None:
            raise self.error
        self.records.append(record)


def make_event(**overrides) -> AuditEvent:
    values = {
        "organization_id": uuid4(),
        "actor_user_id": uuid4(),
        "event_type": "agent.run.completed",
        "outcome": "success",
        "target_type": "agent_run",
        "target_id": "run-123",
        "trace_id": "trace-123",
        "details": {"request_id": "request-123", "latency_ms": 42},
    }
    values.update(overrides)
    return AuditEvent(**values)


def test_audit_event_serializes_only_allowlisted_metadata():
    event = make_event()

    record = event.to_record()

    assert record["event_type"] == "agent.run.completed"
    assert record["outcome"] == "success"
    assert record["details"] == {"request_id": "request-123", "latency_ms": 42}
    assert "message" not in record["details"]


@pytest.mark.parametrize(
    "details",
    [
        {"prompt": "private user prompt"},
        {"access_token": "secret"},
        {"provider_response": "raw response"},
        {"unknown": "value"},
    ],
)
def test_audit_event_rejects_raw_or_unknown_detail_fields(details):
    with pytest.raises(ValueError):
        make_event(details=details).to_record()


def test_audit_event_rejects_free_text_and_oversized_values():
    with pytest.raises(ValueError):
        make_event(details={"status": "user asked to delete all my data"}).to_record()
    with pytest.raises(ValueError):
        make_event(target_id="x" * 161).to_record()


@pytest.mark.asyncio
async def test_audit_writer_persists_valid_event():
    repository = AuditRepositoryFake()
    writer = AuditEventWriter(repository)

    assert await writer.record(make_event()) is True
    assert len(repository.records) == 1


@pytest.mark.asyncio
async def test_audit_writer_returns_false_for_best_effort_failure():
    repository = AuditRepositoryFake(error=RuntimeError("database unavailable"))
    writer = AuditEventWriter(repository)

    assert await writer.record(make_event()) is False


@pytest.mark.asyncio
async def test_audit_writer_propagates_required_persistence_failure():
    repository = AuditRepositoryFake(error=RuntimeError("database unavailable"))
    writer = AuditEventWriter(repository)

    with pytest.raises(RuntimeError, match="database unavailable"):
        await writer.record(make_event(), required=True)


@pytest.mark.asyncio
async def test_supabase_audit_insert_uses_server_credential_and_fixed_table():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(201)

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-secret",
        transport=httpx.MockTransport(handler),
    )
    event = make_event().to_record()

    await client.insert_audit_event(event)

    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/rest/v1/audit_events"
    assert request.headers["authorization"] == "Bearer server-secret"
    assert request.headers["prefer"] == "return=minimal"


@pytest.mark.asyncio
async def test_supabase_audit_insert_rejects_extra_fields_before_network():
    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(201)
        ),
    )
    record = make_event().to_record()
    record["raw_prompt"] = "must never be persisted"

    with pytest.raises(ValueError, match="fixed persistence contract"):
        await client.insert_audit_event(record)


def test_audit_writer_migration_keeps_client_writes_disabled():
    migration = (
        Path(__file__).parents[1]
        / "supabase"
        / "migrations"
        / "20261208110000_dang_audit_writer_boundary.sql"
    ).read_text(encoding="utf-8").lower()

    assert "revoke all on table public.audit_events" in migration
    assert "from public, anon, authenticated, service_role" in migration
    assert "grant select on table public.audit_events to authenticated" in migration
    assert "grant insert on table public.audit_events to service_role" in migration
    assert "grant update" not in migration
    assert "grant delete" not in migration
    assert "from public, anon, authenticated, service_role" in migration


@pytest.mark.asyncio
async def test_audit_writer_best_effort_mode_handles_invalid_event_contract():
    writer = AuditEventWriter(AuditRepositoryFake())
    invalid_event = make_event(event_type="unapproved.event")

    assert await writer.record(invalid_event) is False


@pytest.mark.asyncio
async def test_audit_writer_required_mode_rejects_invalid_event_contract():
    writer = AuditEventWriter(AuditRepositoryFake())
    invalid_event = make_event(event_type="unapproved.event")

    with pytest.raises(ValueError, match="event type is not allowlisted"):
        await writer.record(invalid_event, required=True)


def test_approval_decisions_write_metadata_audit_in_the_same_sql_transaction():
    migration = (
        Path(__file__).parents[1]
        / "supabase"
        / "migrations"
        / "20261208120000_dang_approval_audit_events.sql"
    ).read_text(encoding="utf-8").lower()

    assert "insert into public.audit_events" in migration
    assert "'approval.decided'" in migration
    assert "v_actor_id" in migration
    assert "v_approval.organization_id" in migration
    assert "jsonb_build_object('status', p_decision)" in migration
    assert "jsonb_build_object('reason', p_reason)" not in migration
    assert "security definer" in migration
    assert "set search_path = ''" in migration


@pytest.mark.asyncio
async def test_supabase_audit_insert_revalidates_canonical_event_before_network():
    requests: list[httpx.Request] = []
    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-secret",
        transport=httpx.MockTransport(
            lambda request: (requests.append(request), httpx.Response(201))[1]
        ),
    )
    record = make_event().to_record()
    record["details"] = {"prompt": "must not pass repository boundary"}

    with pytest.raises(ValueError, match="canonical event contract"):
        await client.insert_audit_event(record)

    assert requests == []


def test_approval_request_creation_writes_audit_only_for_new_pending_request():
    migration = (
        Path(__file__).parents[1]
        / "supabase"
        / "migrations"
        / "20261126210000_dang_private_approval_execution_payloads.sql"
    ).read_text(encoding="utf-8").lower()

    assert "v_created := found" in migration
    assert "if v_created then" in migration
    assert "'approval.requested'" in migration
    assert "insert into public.audit_events" in migration
    assert "insert into public.approval_execution_payloads" in migration
    assert "do nothing" in migration
    assert "set search_path = ''" in migration



def test_audit_event_accepts_bounded_membership_role_transition_metadata():
    event = make_event(
        event_type="organization.permission.changed",
        target_type="user",
        target_id=str(uuid4()),
        details={
            "previous_role": "viewer",
            "new_role": "operator",
            "status": "active",
            "source": "database_trigger",
        },
    )

    record = event.to_record()

    assert record["event_type"] == "organization.permission.changed"
    assert record["details"]["previous_role"] == "viewer"
    assert record["details"]["new_role"] == "operator"



def test_workflow_audit_events_accept_only_bounded_lifecycle_metadata():
    event = make_event(
        event_type="workflow.run.admitted",
        target_type="workflow_run",
        target_id="run-123",
        details={
            "workflow_key": "order.follow_up",
            "definition_version": 2,
            "trigger_kind": "manual",
            "status": "accepted",
            "idempotency_key_hash": "a" * 64,
        },
    )

    record = event.to_record()

    assert record["event_type"] == "workflow.run.admitted"
    assert record["target_type"] == "workflow_run"
    assert record["details"]["definition_version"] == 2


def test_workflow_audit_event_rejects_raw_workflow_payload():
    event = make_event(
        event_type="workflow.run.admitted",
        target_type="workflow_run",
        details={"workflow_key": "order.follow_up", "prompt": "private payload"},
    )
    with pytest.raises(ValueError, match="not allowlisted"):
        event.to_record()


@pytest.mark.parametrize(
    ("event_type", "target_type", "details"),
    [
        (
            "workflow.step.started",
            "workflow_step",
            {"run_id": "run-123", "node_id": "check", "status": "running"},
        ),
        (
            "workflow.run.completed",
            "workflow_run",
            {"run_id": "run-123", "status": "completed"},
        ),
    ],
)
def test_workflow_step_and_run_lifecycle_audit_is_allowlisted(
    event_type, target_type, details
):
    event = make_event(
        event_type=event_type,
        target_type=target_type,
        target_id="run-123",
        details=details,
    )

    record = event.to_record()

    assert record["event_type"] == event_type
    assert record["target_type"] == target_type
