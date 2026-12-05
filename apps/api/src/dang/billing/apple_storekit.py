from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid5

from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent

# This namespace is a permanent DANG protocol constant. Do not rotate it after
# purchases exist; StoreKit appAccountToken must remain stable for the org.
_APP_ACCOUNT_NAMESPACE = UUID("b1c92f8d-4c0d-5b74-9b43-3e5b0d1b3d81")


class ApplePurchaseVerificationRejectedError(ValueError):
    """The signed transaction is invalid or does not belong to this DANG org."""


class ApplePurchaseVerificationUnavailableError(RuntimeError):
    """Apple transaction verification could not complete safely."""


def apple_app_account_token(organization_id: UUID) -> str:
    """Return a stable, non-PII UUID used as StoreKit appAccountToken."""
    return str(uuid5(_APP_ACCOUNT_NAMESPACE, f"dang-organization:{organization_id}"))


class AppleStoreKitPurchaseVerifier:
    """Verify StoreKit 2 signed transactions with Apple's official server library.

    The raw JWS is transient input only. It is never logged, returned, or persisted.
    The official verifier checks Apple's certificate chain, signature, bundle ID,
    and configured environment before this adapter checks tenant binding.
    """

    def __init__(
        self,
        *,
        bundle_id: str,
        environment: str,
        root_certificates: list[bytes],
        app_apple_id: int | None = None,
        signed_data_verifier=None,
    ) -> None:
        if not bundle_id or bundle_id.strip() != bundle_id or "." not in bundle_id:
            raise ValueError("A valid Apple bundle ID is required")
        normalized_environment = environment.strip().lower()
        if normalized_environment not in {"sandbox", "production"}:
            raise ValueError("Apple environment must be Sandbox or Production")
        if not root_certificates or any(not isinstance(cert, bytes) or not cert for cert in root_certificates):
            raise ValueError("At least one Apple root certificate is required")
        if normalized_environment == "production" and (
            isinstance(app_apple_id, bool) or not isinstance(app_apple_id, int) or app_apple_id <= 0
        ):
            raise ValueError("A positive Apple app ID is required in Production")

        self._bundle_id = bundle_id
        self._environment = normalized_environment
        if signed_data_verifier is None:
            try:
                from appstoreserverlibrary.models.Environment import Environment
                from appstoreserverlibrary.signed_data_verifier import SignedDataVerifier
            except ImportError as exc:
                raise RuntimeError(
                    "Install the apple_iap optional dependency to enable Apple billing"
                ) from exc
            apple_environment = (
                Environment.PRODUCTION
                if normalized_environment == "production"
                else Environment.SANDBOX
            )
            signed_data_verifier = SignedDataVerifier(
                root_certificates,
                True,
                apple_environment,
                bundle_id,
                app_apple_id,
            )
        self._signed_data_verifier = signed_data_verifier

    async def verify_notification(self, signed_payload: str):
        """Verify an App Store Server Notifications V2 signed payload and nested transaction."""
        if (
            not isinstance(signed_payload, str)
            or not signed_payload
            or len(signed_payload) > 65_536
            or len(signed_payload.split(".")) != 3
            or any(char.isspace() for char in signed_payload)
        ):
            raise ApplePurchaseVerificationRejectedError(
                "A valid signed App Store notification is required"
            )
        try:
            notification = await asyncio.to_thread(
                self._signed_data_verifier.verify_and_decode_notification,
                signed_payload,
            )
        except Exception as exc:
            status = getattr(getattr(exc, "status", None), "name", "")
            if status == "RETRYABLE_VERIFICATION_FAILURE":
                raise ApplePurchaseVerificationUnavailableError(
                    "Apple notification certificate verification is temporarily unavailable"
                ) from exc
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed notification verification failed"
            ) from exc

        data = getattr(notification, "data", None)
        if data is None:
            return notification, None, None, None
        bundle_id = getattr(data, "bundleId", None)
        notification_environment = getattr(data, "environment", None)
        environment = getattr(
            notification_environment, "value", notification_environment
        )
        expected_environment = "Production" if self._environment == "production" else "Sandbox"
        if bundle_id != self._bundle_id or environment != expected_environment:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification application identity does not match server configuration"
            )
        apple_subscription_status = getattr(data, "status", None)
        apple_subscription_status = getattr(apple_subscription_status, "value", apple_subscription_status)
        if apple_subscription_status is not None and (
            isinstance(apple_subscription_status, bool)
            or not isinstance(apple_subscription_status, int)
            or apple_subscription_status not in {1, 2, 3, 4, 5}
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification contains an invalid subscription status"
            )
        signed_renewal_info = getattr(data, "signedRenewalInfo", None)
        renewal_info = None
        if signed_renewal_info is not None:
            try:
                renewal_info = await asyncio.to_thread(
                    self._signed_data_verifier.verify_and_decode_renewal_info,
                    signed_renewal_info,
                )
            except Exception as exc:
                status = getattr(getattr(exc, "status", None), "name", "")
                if status == "RETRYABLE_VERIFICATION_FAILURE":
                    raise ApplePurchaseVerificationUnavailableError(
                        "Apple renewal information verification is temporarily unavailable"
                    ) from exc
                raise ApplePurchaseVerificationRejectedError(
                    "Apple signed renewal information verification failed"
                ) from exc

        signed_transaction = getattr(data, "signedTransactionInfo", None)
        if signed_transaction is None:
            return notification, None, renewal_info, apple_subscription_status
        try:
            transaction = await asyncio.to_thread(
                self._signed_data_verifier.verify_and_decode_transaction,
                signed_transaction,
            )
        except Exception as exc:
            status = getattr(getattr(exc, "status", None), "name", "")
            if status == "RETRYABLE_VERIFICATION_FAILURE":
                raise ApplePurchaseVerificationUnavailableError(
                    "Apple notification transaction verification is temporarily unavailable"
                ) from exc
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification transaction verification failed"
            ) from exc
        return notification, (signed_transaction, transaction), renewal_info, apple_subscription_status

    async def verify_history_transaction(
        self,
        *,
        organization_id: UUID,
        original_transaction_id: str,
        signed_transaction_jws: str,
    ):
        """Verify one paginated history JWS and bind it to the existing organization chain."""
        if (
            not isinstance(signed_transaction_jws, str)
            or not signed_transaction_jws
            or len(signed_transaction_jws) > 32_768
            or len(signed_transaction_jws.split(".")) != 3
            or any(char.isspace() for char in signed_transaction_jws)
        ):
            raise ApplePurchaseVerificationRejectedError(
                "A valid signed StoreKit history transaction is required"
            )
        try:
            transaction = await asyncio.to_thread(
                self._signed_data_verifier.verify_and_decode_transaction,
                signed_transaction_jws,
            )
        except Exception as exc:
            status = getattr(getattr(exc, "status", None), "name", "")
            if status == "RETRYABLE_VERIFICATION_FAILURE":
                raise ApplePurchaseVerificationUnavailableError(
                    "Apple history transaction verification is temporarily unavailable"
                ) from exc
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed history transaction verification failed"
            ) from exc

        transaction_environment = getattr(transaction, "environment", None)
        transaction_environment = getattr(
            transaction_environment, "value", transaction_environment
        )
        expected_environment = (
            "Production" if self._environment == "production" else "Sandbox"
        )
        if (
            getattr(transaction, "bundleId", None) != self._bundle_id
            or transaction_environment != expected_environment
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction application identity does not match"
            )
        app_account_token = getattr(transaction, "appAccountToken", None)
        try:
            received_account_token = str(UUID(str(app_account_token)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction has no valid organization binding"
            ) from exc
        if received_account_token != apple_app_account_token(organization_id):
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction is not bound to this organization"
            )

        original_id = getattr(transaction, "originalTransactionId", None)
        transaction_id = getattr(transaction, "transactionId", None)
        product_id = getattr(transaction, "productId", None)
        transaction_type = getattr(transaction, "type", None)
        transaction_type = getattr(transaction_type, "value", transaction_type)
        is_upgraded = getattr(transaction, "isUpgraded", False)
        signed_date_ms = getattr(transaction, "signedDate", None)
        expires_date_ms = getattr(transaction, "expiresDate", None)
        if original_id != original_transaction_id:
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction belongs to a different original transaction"
            )
        if (
            not isinstance(transaction_id, str)
            or not transaction_id.isdigit()
            or len(transaction_id) > 64
            or not isinstance(product_id, str)
            or not product_id
            or len(product_id) > 200
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction identifiers are invalid"
            )
        if transaction_type != "Auto-Renewable Subscription":
            raise ApplePurchaseVerificationRejectedError(
                "Apple history contains a non-subscription transaction"
            )
        if not isinstance(is_upgraded, bool):
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction upgrade flag is invalid"
            )
        if (
            isinstance(signed_date_ms, bool)
            or not isinstance(signed_date_ms, int)
            or signed_date_ms <= 0
            or isinstance(expires_date_ms, bool)
            or not isinstance(expires_date_ms, int)
            or expires_date_ms <= 0
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple history transaction timestamps are invalid"
            )
        return transaction

    async def verify_renewal_info(self, signed_renewal_info: str):
        """Verify an App Store-signed renewal payload before reading its fields."""
        if (
            not isinstance(signed_renewal_info, str)
            or not signed_renewal_info
            or len(signed_renewal_info) > 32_768
            or len(signed_renewal_info.split(".")) != 3
            or any(char.isspace() for char in signed_renewal_info)
        ):
            raise ApplePurchaseVerificationRejectedError(
                "A valid signed StoreKit renewal payload is required"
            )
        try:
            renewal = await asyncio.to_thread(
                self._signed_data_verifier.verify_and_decode_renewal_info,
                signed_renewal_info,
            )
        except Exception as exc:
            status = getattr(getattr(exc, "status", None), "name", "")
            if status == "RETRYABLE_VERIFICATION_FAILURE":
                raise ApplePurchaseVerificationUnavailableError(
                    "Apple renewal information verification is temporarily unavailable"
                ) from exc
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed renewal information verification failed"
            ) from exc
        return renewal

    async def verify_subscription(
        self,
        *,
        organization_id: UUID,
        signed_transaction_jws: str,
    ) -> VerifiedProviderEvent:
        if (
            not isinstance(signed_transaction_jws, str)
            or not signed_transaction_jws
            or len(signed_transaction_jws) > 32_768
            or len(signed_transaction_jws.split(".")) != 3
            or any(char.isspace() for char in signed_transaction_jws)
        ):
            raise ApplePurchaseVerificationRejectedError("A valid signed StoreKit transaction is required")

        try:
            transaction = await asyncio.to_thread(
                self._signed_data_verifier.verify_and_decode_transaction,
                signed_transaction_jws,
            )
        except Exception as exc:
            status = getattr(getattr(exc, "status", None), "name", "")
            if status == "RETRYABLE_VERIFICATION_FAILURE":
                raise ApplePurchaseVerificationUnavailableError(
                    "Apple certificate revocation verification is temporarily unavailable"
                ) from exc
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed transaction verification failed"
            ) from exc

        bundle_id = getattr(transaction, "bundleId", None)
        transaction_environment = getattr(transaction, "environment", None)
        transaction_environment_value = getattr(
            transaction_environment, "value", transaction_environment
        )
        expected_environment = "Production" if self._environment == "production" else "Sandbox"
        product_id = getattr(transaction, "productId", None)
        transaction_type = getattr(transaction, "type", None)
        transaction_type_value = getattr(transaction_type, "value", transaction_type)
        is_upgraded = getattr(transaction, "isUpgraded", False)
        app_account_token = getattr(transaction, "appAccountToken", None)
        transaction_id = getattr(transaction, "transactionId", None)
        original_transaction_id = getattr(transaction, "originalTransactionId", None)
        expires_date_ms = getattr(transaction, "expiresDate", None)
        revocation_date_ms = getattr(transaction, "revocationDate", None)
        signed_date_ms = getattr(transaction, "signedDate", None)

        if bundle_id != self._bundle_id:
            raise ApplePurchaseVerificationRejectedError("Apple transaction bundle ID does not match")
        if transaction_environment_value != expected_environment:
            raise ApplePurchaseVerificationRejectedError(
                "Apple transaction environment does not match server configuration"
            )
        if is_upgraded is not None and not isinstance(is_upgraded, bool):
            raise ApplePurchaseVerificationRejectedError("Apple transaction upgrade flag is invalid")
        if transaction_type_value != "Auto-Renewable Subscription" or is_upgraded is True:
            raise ApplePurchaseVerificationRejectedError(
                "Only current auto-renewable subscription transactions are supported"
            )
        if not isinstance(product_id, str) or not product_id or len(product_id) > 200:
            raise ApplePurchaseVerificationRejectedError("Apple transaction product ID is invalid")
        try:
            received_account_token = str(UUID(str(app_account_token)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ApplePurchaseVerificationRejectedError(
                "Apple transaction has no valid organization account binding"
            ) from exc
        if received_account_token != apple_app_account_token(organization_id):
            raise ApplePurchaseVerificationRejectedError(
                "Apple transaction is not bound to this organization"
            )
        if (
            not isinstance(transaction_id, str)
            or not transaction_id.isdigit()
            or len(transaction_id) > 64
            or not isinstance(original_transaction_id, str)
            or not original_transaction_id.isdigit()
            or len(original_transaction_id) > 64
        ):
            raise ApplePurchaseVerificationRejectedError("Apple transaction identifiers are invalid")
        if isinstance(expires_date_ms, bool) or not isinstance(expires_date_ms, int) or expires_date_ms <= 0:
            raise ApplePurchaseVerificationRejectedError(
                "Apple transaction does not contain a valid subscription expiry"
            )
        if revocation_date_ms is not None and (
            isinstance(revocation_date_ms, bool)
            or not isinstance(revocation_date_ms, int)
            or revocation_date_ms <= 0
        ):
            raise ApplePurchaseVerificationRejectedError("Apple transaction revocation date is invalid")
        if (
            isinstance(signed_date_ms, bool)
            or not isinstance(signed_date_ms, int)
            or signed_date_ms <= 0
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple transaction does not contain a valid signed date"
            )

        try:
            period_end = datetime.fromtimestamp(expires_date_ms / 1000, tz=UTC)
            provider_event_at = datetime.fromtimestamp(signed_date_ms / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError) as exc:
            raise ApplePurchaseVerificationRejectedError(
                "Apple transaction expiry is outside the supported timestamp range"
            ) from exc
        if revocation_date_ms is not None:
            subscription_status = SubscriptionStatus.CANCELED
        elif period_end <= datetime.now(UTC):
            subscription_status = SubscriptionStatus.EXPIRED
        else:
            subscription_status = SubscriptionStatus.ACTIVE

        return VerifiedProviderEvent(
            provider="apple_iap",
            event_id=f"apple-transaction:{transaction_id}",
            event_type="storekit_transaction_verified",
            organization_id=organization_id,
            subscription_status=subscription_status,
            current_period_end=period_end,
            provider_subscription_id=f"apple-subscription:{original_transaction_id}",
            cancel_at_period_end=False,
            purchase_acknowledged=True,
            product_id=product_id,
            provider_event_at=provider_event_at,
        )
