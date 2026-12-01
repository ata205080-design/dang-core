from datetime import UTC, datetime
from uuid import UUID

import pytest

from dang.privacy.queue import SupabaseAccountDeletionQueue

REQUEST = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("22222222-2222-4222-8222-222222222222")
LEASE = UUID("33333333-3333-4333-8333-333333333333")


class FakeSupabase:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def rpc(self, name, payload, **kwargs):
        self.calls.append((name, payload, kwargs))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


async def test_claim_parses_one_leased_request_and_empty_queue():
    db = FakeSupabase([
        [{"request_id": str(REQUEST), "user_id": str(USER), "lease_token": str(LEASE), "lease_expires_at": "2026-11-28T10:05:00+00:00", "attempt_count": 1}],
        [],
    ])
    queue = SupabaseAccountDeletionQueue(db)
    job = await queue.claim()
    assert job is not None and job.request_id == REQUEST and job.user_id == USER
    assert job.lease_token == LEASE and job.attempt_count == 1
    assert await queue.claim() is None
    assert db.calls[0] == ("claim_account_deletion_request", {}, {})


@pytest.mark.parametrize("payload", [None, {}, [{"request_id": str(REQUEST)}], [{"request_id": str(REQUEST), "user_id": str(USER), "lease_token": str(LEASE), "lease_expires_at": "2026-11-28T10:05:00", "attempt_count": 1}]])
async def test_claim_rejects_malformed_or_timezone_naive_payload(payload):
    with pytest.raises(ValueError):
        await SupabaseAccountDeletionQueue(FakeSupabase([payload])).claim()


async def test_heartbeat_uses_fencing_token_and_validates_timestamp():
    db = FakeSupabase(["2026-11-28T10:10:00+00:00", None, "2026-11-28T10:10:00"])
    queue = SupabaseAccountDeletionQueue(db)
    assert await queue.heartbeat(request_id=REQUEST, lease_token=LEASE) == datetime(2026, 11, 28, 10, 10, tzinfo=UTC)
    assert await queue.heartbeat(request_id=REQUEST, lease_token=LEASE) is None
    with pytest.raises(ValueError):
        await queue.heartbeat(request_id=REQUEST, lease_token=LEASE)
    assert db.calls[0][1] == {"p_request_id": str(REQUEST), "p_lease_token": str(LEASE)}


async def test_retry_validates_error_code_and_result():
    db = FakeSupabase([True])
    queue = SupabaseAccountDeletionQueue(db)
    assert await queue.retry(request_id=REQUEST, lease_token=LEASE, error_code="TRANSIENT_ERROR", retryable=True)
    assert db.calls[0][1]["p_retryable"] is True
    with pytest.raises(ValueError):
        await queue.retry(request_id=REQUEST, lease_token=LEASE, error_code="contains pii", retryable=True)


async def test_manual_review_listing_returns_only_valid_operational_fields():
    db = FakeSupabase([[{"request_id": str(REQUEST), "requested_at": "2026-11-28T10:00:00+00:00", "attempt_count": 5, "last_error_code": "NON_RETRYABLE"}]])
    items = await SupabaseAccountDeletionQueue(db).list_manual_review()
    assert items[0]["request_id"] == REQUEST
    assert items[0]["last_error_code"] == "NON_RETRYABLE"


async def test_recover_finalized_returns_only_a_nonnegative_integer_count():
    queue = SupabaseAccountDeletionQueue(FakeSupabase([2]))
    assert await queue.recover_finalized() == 2


@pytest.mark.parametrize("payload", [True, -1, "2", None])
async def test_recover_finalized_rejects_malformed_counts(payload):
    queue = SupabaseAccountDeletionQueue(FakeSupabase([payload]))
    with pytest.raises(TypeError):
        await queue.recover_finalized()


async def test_begin_and_complete_finalization_use_fenced_rpc_contracts():
    db = FakeSupabase([True, False])
    queue = SupabaseAccountDeletionQueue(db)
    assert await queue.begin_finalization(request_id=REQUEST, lease_token=LEASE) is True
    assert await queue.complete_finalization(request_id=REQUEST, lease_token=LEASE) is False
    assert db.calls == [
        ("begin_account_deletion_finalization", {"p_request_id": str(REQUEST), "p_lease_token": str(LEASE)}, {}),
        ("complete_account_deletion_finalization", {"p_request_id": str(REQUEST), "p_lease_token": str(LEASE)}, {}),
    ]


async def test_preflight_returns_blocker_codes_for_database_safety_gate():
    result = {"can_finalize": False, "blockers": [{"code": "ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED", "count": 1}]}
    queue = SupabaseAccountDeletionQueue(FakeSupabase([result]))
    assert await queue.preflight(USER) == ("ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED",)


async def test_preflight_accepts_clear_account_with_no_blockers():
    queue = SupabaseAccountDeletionQueue(FakeSupabase([{"can_finalize": True, "blockers": []}]))
    assert await queue.preflight(USER) == ()


@pytest.mark.parametrize("payload", [
    {"can_finalize": True, "blockers": [{"code": "BLOCKED", "count": 1}]},
    {"can_finalize": False, "blockers": [{"code": "BLOCKED", "count": 0}]},
    {"can_finalize": False, "blockers": [{"code": "bad-code", "count": 1}]},
    None,
])
async def test_preflight_rejects_inconsistent_or_malformed_results(payload):
    queue = SupabaseAccountDeletionQueue(FakeSupabase([payload]))
    with pytest.raises(TypeError):
        await queue.preflight(USER)
