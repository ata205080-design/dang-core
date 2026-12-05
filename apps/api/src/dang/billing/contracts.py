from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from uuid import UUID


class SubscriptionStatus(StrEnum):
    PENDING = "pending"
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    GRACE_PERIOD = "grace_period"
    SUSPENDED = "suspended"
    CANCELED = "canceled"
    EXPIRED = "expired"


class UsageCategory(StrEnum):
    MODEL_INPUT = "model_input"
    MODEL_OUTPUT = "model_output"
    TOOL_EXECUTION = "tool_execution"
    MEMORY_STORAGE = "memory_storage"
    KNOWLEDGE_STORAGE = "knowledge_storage"
    WORKFLOW_EXECUTION = "workflow_execution"
    COMPUTE = "compute"


class LedgerEntryType(StrEnum):
    CHARGE = "charge"
    PAYMENT = "payment"
    REFUND = "refund"
    CREDIT = "credit"
    ADJUSTMENT = "adjustment"


@dataclass(frozen=True, slots=True)
class UsageRecord:
    organization_id: UUID
    idempotency_key: str
    category: UsageCategory
    quantity: Decimal
    unit: str
    unit_price_minor: int
    currency: str = "EUR"
    provider: str | None = None
    model: str | None = None
    metadata: dict[str, str] | None = None

    def __post_init__(self) -> None:
        if not self.idempotency_key.strip() or len(self.idempotency_key) > 200:
            raise ValueError("A bounded, non-empty idempotency key is required")
        if not self.quantity.is_finite() or self.quantity <= 0:
            raise ValueError("Usage quantity must be finite and positive")
        if self.unit_price_minor < 0:
            raise ValueError("Unit price cannot be negative")
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise ValueError("Currency must be a three-letter code")
        if not self.unit.strip():
            raise ValueError("Usage unit is required")

    @property
    def amount_minor(self) -> int:
        amount = self.quantity * Decimal(self.unit_price_minor)
        return int(amount.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True, slots=True)
class CostBreakdown:
    currency: str
    usage_total_minor: int
    subscription_minor: int
    tax_minor: int = 0
    credits_minor: int = 0

    @property
    def amount_due_minor(self) -> int:
        if min(self.usage_total_minor, self.subscription_minor, self.tax_minor, self.credits_minor) < 0:
            raise ValueError("Cost components cannot be negative")
        return max(0, self.usage_total_minor + self.subscription_minor + self.tax_minor - self.credits_minor)


def subscription_entitled(status: SubscriptionStatus) -> bool:
    """Only explicitly billable access states grant entitlements."""
    return status in {
        SubscriptionStatus.TRIALING,
        SubscriptionStatus.ACTIVE,
        SubscriptionStatus.GRACE_PERIOD,
    }


@dataclass(frozen=True, slots=True)
class GooglePlayLineItem:
    """Bounded, normalized fields needed to reason about Play plan transitions."""

    product_id: str
    expiry_time: datetime | None
    deferred_replacement_product_id: str | None = None
    replacement_product_id: str | None = None
    replacement_mode: str | None = None


@dataclass(frozen=True, slots=True)
class VerifiedProviderEvent:
    provider: str
    event_id: str
    event_type: str
    organization_id: UUID | None
    subscription_status: SubscriptionStatus | None = None
    current_period_end: datetime | None = None
    provider_subscription_id: str | None = None
    cancel_at_period_end: bool = False
    purchase_acknowledged: bool = False
    product_id: str | None = None
    # Raw predecessor tokens are transient verifier output only. Hide them from
    # repr to reduce accidental disclosure through diagnostics or assertions.
    linked_purchase_token: str | None = field(default=None, repr=False)
    expired_purchase_token: str | None = field(default=None, repr=False)
    obfuscated_external_account_id: str | None = None
    expired_obfuscated_external_account_id: str | None = None
    line_items: tuple[GooglePlayLineItem, ...] = ()

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.event_id.strip() or not self.event_type.strip():
            raise ValueError("Provider, event ID, and event type are required")


class GooglePlayPurchaseVerifier:
    """Adapter contract. Production verification must call Google from a trusted backend."""

    async def verify_subscription(
        self, *, package_name: str, product_id: str, purchase_token: str
    ) -> VerifiedProviderEvent:
        raise NotImplementedError("Configure the Google Play Developer API adapter before enabling purchases")
