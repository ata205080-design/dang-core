import json
from uuid import UUID

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.queue import SupabaseKnowledgeIngestionQueue

ORG = UUID("11111111-1111-4111-8111-111111111111")
DOC = UUID("22222222-2222-4222-8222-222222222222")
JOB = UUID("33333333-3333-4333-8333-333333333333")
LEASE = UUID("44444444-4444-4444-8444-444444444444")


def _client(handler):
    return SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_enqueue_uses_verified_user_token_and_tenant_arguments():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=str(JOB))

    queue = SupabaseKnowledgeIngestionQueue(_client(handler))
    result = await queue.enqueue(
        organization_id=ORG,
        document_id=DOC,
        access_token="user-token",
    )
    assert result == JOB
    assert observed[0].url.path.endswith("/rpc/enqueue_knowledge_ingestion")
    assert observed[0].headers["Authorization"] == "Bearer user-token"
    assert json.loads(observed[0].content) == {
        "p_organization_id": str(ORG),
        "p_document_id": str(DOC),
    }


@pytest.mark.asyncio
async def test_claim_uses_service_role_and_validates_tenant_scoped_object_path():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "job_id": str(JOB),
                    "organization_id": str(ORG),
                    "document_id": str(DOC),
                    "source_uri": f"{ORG}/{DOC}/policy.pdf",
                    "title": "policy.pdf",
                    "metadata": {"filename": "policy.pdf", "content_type": "application/pdf"},
                    "lease_token": str(LEASE),
                    "attempts": 1,
                }
            ],
        )

    queue = SupabaseKnowledgeIngestionQueue(_client(handler))
    jobs = await queue.claim(worker_id="worker-a", limit=3, lease_seconds=600)
    assert len(jobs) == 1
    assert jobs[0].job_id == JOB
    assert observed[0].headers["Authorization"] == "Bearer service-secret"
    assert json.loads(observed[0].content)["p_limit"] == 3


@pytest.mark.asyncio
async def test_claim_rejects_cross_tenant_storage_object_path():
    def handler(request):
        return httpx.Response(
            200,
            json=[
                {
                    "job_id": str(JOB),
                    "organization_id": str(ORG),
                    "document_id": str(DOC),
                    "source_uri": f"{ORG}/99999999-9999-4999-8999-999999999999/policy.pdf",
                    "title": "policy.pdf",
                    "metadata": {"filename": "policy.pdf"},
                    "lease_token": str(LEASE),
                    "attempts": 1,
                }
            ],
        )

    queue = SupabaseKnowledgeIngestionQueue(_client(handler))
    with pytest.raises(ValueError, match="invalid ingestion job"):
        await queue.claim(worker_id="worker-a")


@pytest.mark.asyncio
async def test_heartbeat_and_fail_are_service_role_only_rpc_calls():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=True)

    queue = SupabaseKnowledgeIngestionQueue(_client(handler))
    assert await queue.heartbeat(job_id=JOB, lease_token=LEASE)
    assert await queue.fail(
        job_id=JOB,
        lease_token=LEASE,
        error_code="invalid_document",
        retryable=False,
    )
    assert all(
        request.headers["Authorization"] == "Bearer service-secret"
        for request in observed
    )
    assert json.loads(observed[1].content)["p_error_code"] == "invalid_document"


@pytest.mark.asyncio
async def test_queue_rejects_invalid_worker_batch_parameters():
    queue = SupabaseKnowledgeIngestionQueue(_client(lambda request: httpx.Response(200, json=[])))
    with pytest.raises(ValueError, match="batch size"):
        await queue.claim(worker_id="worker-a", limit=0)
    with pytest.raises(ValueError, match="lease"):
        await queue.claim(worker_id="worker-a", lease_seconds=10)
