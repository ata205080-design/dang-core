from decimal import Decimal
from uuid import uuid4

import pytest

from dang.billing.contracts import (
    CostBreakdown,
    SubscriptionStatus,
    UsageCategory,
    UsageRecord,
    subscription_entitled,
)


def test_usage_cost_rounds_minor_units_deterministically():
    record = UsageRecord(
        organization_id=uuid4(),
        idempotency_key="usage-001",
        category=UsageCategory.MODEL_INPUT,
        quantity=Decimal("2.5"),
        unit="1k_tokens",
        unit_price_minor=3,
    )
    assert record.amount_minor == 8


def test_usage_rejects_negative_or_non_finite_quantities():
    for quantity in (Decimal("0"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(ValueError):
            UsageRecord(uuid4(), "usage-002", UsageCategory.COMPUTE, quantity, "second", 1)


def test_cost_breakdown_applies_credits_without_negative_invoice():
    assert CostBreakdown("EUR", 120, 500, tax_minor=20, credits_minor=700).amount_due_minor == 0
    assert CostBreakdown("EUR", 120, 500, tax_minor=20, credits_minor=10).amount_due_minor == 630


def test_only_allowed_subscription_states_grant_entitlements():
    assert subscription_entitled(SubscriptionStatus.ACTIVE)
    assert subscription_entitled(SubscriptionStatus.TRIALING)
    assert subscription_entitled(SubscriptionStatus.GRACE_PERIOD)
    for status in (SubscriptionStatus.PENDING, SubscriptionStatus.PAST_DUE, SubscriptionStatus.SUSPENDED,
                   SubscriptionStatus.CANCELED, SubscriptionStatus.EXPIRED):
        assert not subscription_entitled(status)
