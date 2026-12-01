from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.privacy.finalizer import SupabaseAccountDeletionFinalizer
from dang.privacy.queue import AccountDeletionJob
from dang.privacy.worker import DeletionLeaseLost, ResourceOutcome


class QueueFake:
    def __init__(self, started=True):
        self.started = started
        self.calls = []

    async def begin_finalization(self, *, request_id, lease_token):
        self.calls.append((request_id, lease_token))
        return self.started


class AuthAdminFake:
    def __init__(self):
        self.deleted = []

    async def delete_auth_user(self, user_id):
        self.deleted.append(user_id)


def make_job():
    return AccountDeletionJob(uuid4(), uuid4(), uuid4(), datetime.now(UTC), 1)


@pytest.mark.asyncio
async def test_finalizer_marks_under_lease_before_deleting_auth_identity():
    job = make_job()
    queue, auth = QueueFake(), AuthAdminFake()
    finalizer = SupabaseAccountDeletionFinalizer(queue=queue, auth_admin=auth)
    outcome = ResourceOutcome("profile", "delete", 1, 1, True)
    await finalizer.finalize(job, (outcome,))
    assert queue.calls == [(job.request_id, job.lease_token)]
    assert auth.deleted == [job.user_id]


@pytest.mark.asyncio
async def test_finalizer_never_deletes_identity_when_lease_marker_fails():
    job = make_job()
    queue, auth = QueueFake(started=False), AuthAdminFake()
    finalizer = SupabaseAccountDeletionFinalizer(queue=queue, auth_admin=auth)
    outcome = ResourceOutcome("profile", "delete", 1, 1, True)
    with pytest.raises(DeletionLeaseLost):
        await finalizer.finalize(job, (outcome,))
    assert auth.deleted == []


@pytest.mark.asyncio
async def test_finalizer_requires_all_resource_verification_before_auth_delete():
    job = make_job()
    queue, auth = QueueFake(), AuthAdminFake()
    finalizer = SupabaseAccountDeletionFinalizer(queue=queue, auth_admin=auth)
    outcome = ResourceOutcome("profile", "delete", 1, 1, False)
    with pytest.raises(ValueError, match="verify"):
        await finalizer.finalize(job, (outcome,))
    assert queue.calls == []
    assert auth.deleted == []
