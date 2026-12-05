from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.billing.apple_storekit_service import AppleStoreKitSubscriptionService
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser


class IdentityFake:
    def __init__(self, organization_id, role):
        self.organization_id = organization_id
        self.role = role

    async def authenticate(self, *, access_token, organization_id):
        return AuthenticatedOrganizationUser(
            user_id=uuid4(), organization_id=self.organization_id, role=self.role
        )


class DatabaseFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        if function_name == "resolve_apple_subscription_binding":
            return str(self.organization_id)
        return [{
            "subscription_id": str(uuid4()),
            "subscription_status": "active",
            "was_replayed": False,
        }]


class VerifierFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id

    async def verify_history_transaction(
        self, *, organization_id, original_transaction_id, signed_transaction_jws
    ):
        assert organization_id == self.organization_id
        assert original_transaction_id == "2000000123450000"
        assert signed_transaction_jws == "signed.history.transaction.jws"
        return SimpleNamespace(transactionId="2000000123456789")

    async def verify_subscription(self, *, organization_id, signed_transaction_jws):
        assert organization_id == self.organization_id
        assert signed_transaction_jws == "signed.transaction.jws"
        return VerifiedProviderEvent(
            provider="apple_iap",
            event_id="apple-transaction:2000000123456789",
            event_type="storekit_transaction_verified",
            organization_id=organization_id,
            subscription_status=SubscriptionStatus.ACTIVE,
            current_period_end=datetime.now(UTC) + timedelta(days=30),
            provider_subscription_id="apple-subscription:2000000123450000",
            product_id="dang.pro.monthly",
            provider_event_at=datetime.now(UTC),
        )

    async def verify_renewal_info(self, signed_renewal_info):
        assert signed_renewal_info == "signed.renewal.jws"
        return SimpleNamespace(
            originalTransactionId="2000000123450000",
            environment="Sandbox",
            autoRenewStatus=1,
            signedDate=int(datetime.now(UTC).timestamp() * 1000),
        )


class AppleApiFake:
    def __init__(self):
        self.calls = []

    def get_transaction_history(self, original_transaction_id, revision, request, version):
        return SimpleNamespace(
            bundleId="com.example.dang",
            environment="Sandbox",
            signedTransactions=["signed.history.transaction.jws"],
            hasMore=False,
            revision="history-page-1",
        )

    def get_refund_history(self, original_transaction_id, revision):
        return SimpleNamespace(
            signedTransactions=[],
            hasMore=False,
            revision="refund-page-1",
        )

    def get_all_subscription_statuses(self, original_transaction_id):
        self.calls.append(original_transaction_id)
        return SimpleNamespace(
            bundleId="com.example.dang",
            environment="Sandbox",
            data=[
                SimpleNamespace(
                    lastTransactions=[
                        SimpleNamespace(
                            originalTransactionId=original_transaction_id,
                            status=1,
                            signedTransactionInfo="signed.transaction.jws",
                            signedRenewalInfo="signed.renewal.jws",
                        )
                    ]
                )
            ],
        )


def make_app(organization_id, role):
    identity = IdentityFake(organization_id, role)
    database = DatabaseFake(organization_id)
    verifier = VerifierFake(organization_id)
    service = AppleStoreKitSubscriptionService(client=database, verifier=verifier)
    apple_api = AppleApiFake()
    app = create_app(supabase_client=database, identity_provider=identity)
    app.state.apple_storekit_subscription_service = service
    app.state.apple_store_server_api_client = apple_api
    app.state.settings = SimpleNamespace(
        apple_app_store_environment="Sandbox",
        apple_bundle_id="com.example.dang",
    )
    return app, database, apple_api


@pytest.mark.asyncio
async def test_recovery_endpoint_requires_owner_or_admin_and_reconciles_bound_subscription():
    organization_id = uuid4()
    app, database, apple_api = make_app(organization_id, "admin")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/apple/recover",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "original_transaction_id": "2000000123450000",
                "dry_run": False,
            },
        )

    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert apple_api.calls == ["2000000123450000"]
    assert [call[0] for call in database.calls] == [
        "resolve_apple_subscription_binding",
        "apply_apple_subscription",
    ]
    assert "signed.transaction.jws" not in repr(database.calls)
    assert "signed.renewal.jws" not in repr(database.calls)


@pytest.mark.asyncio
async def test_recovery_endpoint_rejects_non_admin_without_calling_apple():
    organization_id = uuid4()
    app, database, apple_api = make_app(organization_id, "manager")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/apple/recover",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "original_transaction_id": "2000000123450000",
            },
        )

    assert response.status_code == 403
    assert database.calls == []
    assert apple_api.calls == []
