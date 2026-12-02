from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import httpx

from dang.integrations.supabase_rest import SupabaseRestClient


class BillingAccessError(RuntimeError):
    """The authenticated user cannot access the requested organization billing data."""


class BillingConflictError(RuntimeError):
    """An idempotency key was reused with different billing data."""


class BillingUnavailableError(RuntimeError):
    """The billing database or pricing catalog is unavailable."""


@dataclass(frozen=True, slots=True)
class RecordedUsage:
    usage_record_id: UUID
    ledger_entry_id: UUID
    amount_minor: int
    currency: str
    was_replayed: bool


class BillingService:
    """Tenant-scoped usage metering; authoritative pricing and atomic ledgering live in SQL."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    async def record_usage(
        self,
        *,
        organization_id: UUID,
        idempotency_key: str,
        category: str,
        quantity: Decimal,
        unit: str,
        provider: str | None = None,
        model: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> RecordedUsage:
        """Persist metering only from trusted server-side execution code.

        This method deliberately uses the server-held service-role bearer.
        Never expose it through a client-authenticated API endpoint.
        """
        if not idempotency_key.strip() or len(idempotency_key) > 200:
            raise ValueError("A bounded idempotency key is required")
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError("Usage quantity must be finite and positive")
        if not unit.strip() or len(unit) > 64:
            raise ValueError("Usage unit is invalid")
        try:
            result = await self._client.rpc(
                "record_billing_usage",
                {
                    "p_organization_id": str(organization_id),
                    "p_idempotency_key": idempotency_key,
                    "p_category": category,
                    "p_quantity": str(quantity),
                    "p_unit": unit,
                    "p_provider": provider,
                    "p_model": model,
                    "p_metadata": metadata or {},
                },
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {401, 403}:
                raise BillingAccessError("Billing access denied") from exc
            if exc.response.status_code == 409:
                raise BillingConflictError("Billing idempotency conflict") from exc
            raise BillingUnavailableError("Billing database request failed") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise BillingUnavailableError("Billing database request failed") from exc

        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if not isinstance(row, dict):
            raise BillingUnavailableError("Billing RPC returned an invalid response")
        try:
            usage_id = UUID(str(row["usage_record_id"]))
            ledger_id = UUID(str(row["ledger_entry_id"]))
            amount = row["amount_minor"]
            currency = row["currency"]
            replayed = row["was_replayed"]
        except (KeyError, TypeError, ValueError) as exc:
            raise BillingUnavailableError("Billing RPC returned an invalid response") from exc
        if (
            isinstance(amount, bool)
            or not isinstance(amount, int)
            or amount < 0
            or amount > 9_223_372_036_854_775_807
            or not isinstance(currency, str)
            or len(currency) != 3
            or not currency.isascii()
            or not currency.isalpha()
            or not currency.isupper()
            or not isinstance(replayed, bool)
        ):
            raise BillingUnavailableError("Billing RPC returned invalid billing values")
        return RecordedUsage(usage_id, ledger_id, amount, currency, replayed)
