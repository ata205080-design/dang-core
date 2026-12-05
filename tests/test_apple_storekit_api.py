from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.billing.apple_storekit import apple_app_account_token
from dang.billing.apple_storekit_service import AppleStoreKitSubscriptionService
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser


class IdentityFake:
    def __init__(self, organization_id, role="owner"):
        self.organization_id = organization_id
        self.role = role
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        return AuthenticatedOrganizationUser(
            user_id=uuid4(), organization_id=self.organization_id, role=self.role
        )


class DatabaseFake:
    def __init__(self):
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        return [{
            "subscription_id": str(uuid4()),
            "plan_id": str(uuid4()),
            "subscription_status": "active",
            "current_period_end": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
            "cancel_at_period_end": False,
            "was_replayed": False,
        }]


class VerifierFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id

    async def verify_subscription(self, **kwargs):
        return VerifiedProviderEvent(
            provider="apple_iap",
            event_id="apple-transaction:2000000123456789",
            event_type="subscription_active",
            organization_id=self.organization_id,
            subscription_status=SubscriptionStatus.ACTIVE,
            current_period_end=datetime.now(UTC) + timedelta(days=30),
            provider_event_at=datetime.now(UTC),
            provider_subscription_id="apple-subscription:2000000123450000",
            product_id="dang.pro.monthly",
        )


def make_app(organization_id, role="owner"):
    identity = IdentityFake(organization_id, role=role)
    database = DatabaseFake()
    app = create_app(supabase_client=database, identity_provider=identity)
    app.state.apple_storekit_subscription_service = AppleStoreKitSubscriptionService(
        client=database,
        verifier=VerifierFake(organization_id),
    )
    return app, identity, database


@pytest.mark.asyncio
async def test_apple_account_binding_requires_owner_or_admin_and_is_org_scoped():
    organization_id = uuid4()
    app, identity, _ = make_app(organization_id)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/apple/account-binding/{organization_id}",
            headers={"Authorization": "Bearer user-token"},
        )
    assert response.status_code == 200
    assert response.json() == {
        "organization_id": str(organization_id),
        "app_account_token": apple_app_account_token(organization_id),
    }
    assert identity.calls == [("user-token", organization_id)]


@pytest.mark.asyncio
async def test_apple_purchase_activation_requires_owner_or_admin():
    organization_id = uuid4()
    app, _, database = make_app(organization_id, role="manager")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/apple/purchases",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "signed_transaction_jws": "header.payload.signature",
            },
        )
    assert response.status_code == 403
    assert database.calls == []


@pytest.mark.asyncio
async def test_apple_purchase_activation_persists_verified_transaction():
    organization_id = uuid4()
    app, identity, database = make_app(organization_id, role="admin")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/apple/purchases",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "signed_transaction_jws": "header.payload.signature",
            },
        )
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert identity.calls == [("user-token", organization_id)]
    assert database.calls[0][0] == "apply_apple_subscription"
    assert database.calls[0][2] == "user-token"
    assert "header.payload.signature" not in repr(database.calls[0][1])


class NotificationDatabaseFake:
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


class NotificationVerifierFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id

    async def verify_notification(self, signed_payload):
        from types import SimpleNamespace

        return (
            SimpleNamespace(
                rawNotificationType="DID_RENEW",
                notificationUUID="A1B2C3D4-E5F6-4789-ABCD-0123456789AB",
                signedDate=int(datetime(2026, 12, 5, tzinfo=UTC).timestamp() * 1000),
            ),
            (
                "nested.signed.transaction",
                SimpleNamespace(originalTransactionId="2000000123450000"),
            ),
            SimpleNamespace(autoRenewStatus=1, originalTransactionId="2000000123450000"),
            1,
        )

    async def verify_subscription(self, *, organization_id, signed_transaction_jws):
        return VerifiedProviderEvent(
            provider="apple_iap",
            event_id="apple-transaction:2000000123456789",
            event_type="storekit_transaction_verified",
            organization_id=organization_id,
            subscription_status=SubscriptionStatus.ACTIVE,
            current_period_end=datetime.now(UTC) + timedelta(days=30),
            provider_event_at=datetime.now(UTC),
            provider_subscription_id="apple-subscription:2000000123450000",
            cancel_at_period_end=False,
            purchase_acknowledged=True,
            product_id="dang.pro.monthly",
        )


@pytest.mark.asyncio
async def test_apple_server_notification_endpoint_verifies_and_reconciles_without_user_bearer():
    from dang.billing.apple_storekit_service import AppleStoreKitSubscriptionService

    organization_id = uuid4()
    database = NotificationDatabaseFake(organization_id)
    app = create_app(supabase_client=database, identity_provider=IdentityFake(organization_id))
    app.state.apple_storekit_subscription_service = AppleStoreKitSubscriptionService(
        client=database,
        verifier=NotificationVerifierFake(organization_id),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/apple/notifications",
            json={"signedPayload": "header.payload.signature"},
        )

    assert response.status_code == 204
    assert [call[0] for call in database.calls] == [
        "resolve_apple_subscription_binding",
        "apply_apple_subscription",
    ]
    assert all(call[2] is None for call in database.calls)
    assert "nested.signed.transaction" not in repr(database.calls)
