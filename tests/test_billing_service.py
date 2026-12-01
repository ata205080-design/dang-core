from decimal import Decimal
from uuid import uuid4

import pytest

from dang.billing.service import BillingService


class RpcFake:
    def __init__(self):
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        return [{
            "usage_record_id": str(uuid4()),
            "ledger_entry_id": str(uuid4()),
            "amount_minor": 125,
            "currency": "EUR",
            "was_replayed": False,
        }]


@pytest.mark.asyncio
async def test_internal_usage_writer_uses_server_held_service_role_bearer():
    client = RpcFake()
    service = BillingService(client)
    organization_id = uuid4()

    result = await service.record_usage(
        organization_id=organization_id,
        idempotency_key="agent-execution:run-123:input",
        category="model_input",
        quantity=Decimal("2.5"),
        unit="1k_tokens",
        provider="gemini",
        model="gemini-flash",
        metadata={"source": "trusted-agent-runtime", "run_id": "run-123"},
    )

    assert result.amount_minor == 125
    name, payload, access_token = client.calls[0]
    assert name == "record_billing_usage"
    assert payload["p_organization_id"] == str(organization_id)
    assert payload["p_quantity"] == "2.5"
    assert payload["p_metadata"]["source"] == "trusted-agent-runtime"
    # None means SupabaseRestClient selects its server-held service-role key.
    assert access_token is None
