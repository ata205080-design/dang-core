from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play_service import (
    GooglePlaySubscriptionService,
    GooglePlaySubscriptionUnavailableError,
)


class Verifier:
    def __init__(self, event):
        self.event = event
        self.acknowledgements = []

    async def verify_subscription(self, **kwargs):
        return self.event

    async def acknowledge_subscription(self, **kwargs):
        self.acknowledgements.append(kwargs)


class Database:
    def __init__(self, row):
        self.row = row

    async def rpc(self, function_name, payload, *, access_token=None):
        assert function_name == "apply_google_play_subscription"
        return [self.row]


def _event(organization_id, expiry):
    return VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:verified",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=expiry,
        provider_subscription_id="play-subscription:verified",
        cancel_at_period_end=False,
        purchase_acknowledged=False,
    )


def _row(status, expiry):
    return {
        "subscription_id": str(uuid4()),
        "plan_id": str(uuid4()),
        "subscription_status": status,
        "current_period_end": expiry.isoformat(),
        "cancel_at_period_end": False,
        "was_replayed": False,
    }


@pytest.mark.asyncio
async def test_persisted_status_cannot_downgrade_or_override_verified_play_state():
    organization_id = uuid4()
    expiry = datetime.now(UTC) + timedelta(days=30)
    verifier = Verifier(_event(organization_id, expiry))
    database = Database(_row("expired", expiry))
    service = GooglePlaySubscriptionService(client=database, verifier=verifier)

    with pytest.raises(GooglePlaySubscriptionUnavailableError, match="does not match"):
        await service.activate(
            organization_id=organization_id,
            package_name="com.example.dingdang",
            product_id="dingdang.monthly",
            purchase_token="opaque-token",
            access_token="verified-user-token",
        )

    assert verifier.acknowledgements == []


@pytest.mark.asyncio
async def test_persisted_expiry_cannot_extend_beyond_google_verified_expiry():
    organization_id = uuid4()
    expiry = datetime.now(UTC) + timedelta(days=30)
    verifier = Verifier(_event(organization_id, expiry))
    database = Database(_row("active", expiry + timedelta(days=365)))
    service = GooglePlaySubscriptionService(client=database, verifier=verifier)

    with pytest.raises(GooglePlaySubscriptionUnavailableError, match="does not match"):
        await service.activate(
            organization_id=organization_id,
            package_name="com.example.dingdang",
            product_id="dingdang.monthly",
            purchase_token="opaque-token",
            access_token="verified-user-token",
        )

    assert verifier.acknowledgements == []
