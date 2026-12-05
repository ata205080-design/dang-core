# DANG Apple StoreKit 2 Subscription Contract

## Scope

This adapter adds Apple In-App Purchase (StoreKit 2) subscription activation for DANG digital subscriptions. It is not Apple Pay. Apple Pay is a separate payment method and is not the subscription mechanism implemented by this module.

The client sends the StoreKit 2 transaction's signed JWS representation to DANG. The backend verifies it with Apple's official App Store Server Library before changing organization entitlements.

## Trust boundary

- Use Apple's official `app-store-server-library` Python package, pinned to `>=3.1.2,<4`. Version 3.1.2 includes the fix for the published stale-OCSP-response verification advisory.
- Verification uses Apple root certificates supplied as base64-encoded DER values in server configuration, strict bundle ID and environment checks, and online certificate revocation checks.
- Production configuration also requires the numeric App Store app Apple ID.
- The StoreKit transaction must contain the stable DANG organization `appAccountToken` returned by the authenticated account-binding endpoint.
- Product ID, transaction ID, original transaction ID, expiry, and revocation state are read only after signature verification.
- Only current `AUTO_RENEWABLE_SUBSCRIPTION` transactions are accepted; upgraded transactions are rejected.
- The raw signed transaction is never logged, returned, or stored. Only its SHA-256 digest is persisted with the verified event.
- Subscription activation requires an authenticated organization owner or admin. The database RPC repeats that role check.

## API

### Get the organization binding

`GET /v1/billing/apple/account-binding/{organization_id}`

Returns `app_account_token`. The iOS client must set this UUID as StoreKit's `appAccountToken` purchase option. Do not substitute an email, phone number, user name, or organization ID.

### Activate a purchase

`POST /v1/billing/apple/purchases`

Request:

```json
{
  "organization_id": "00000000-0000-4000-8000-000000000000",
  "signed_transaction_jws": "<StoreKit 2 transaction.jwsRepresentation>"
}
```

The backend verifies the JWS and atomically maps the verified product ID to an active `billing_plans.apple_product_id` entry. The original transaction ID is stored as a non-secret provider reference; the transaction ID deduplicates the purchase event.

### App Store Server Notifications V2

`POST /v1/billing/apple/notifications`

Configure this URL as the App Store Server Notifications V2 production and sandbox endpoint in App Store Connect. Apple sends a JSON envelope containing `signedPayload`; the backend verifies the outer notification JWS and its nested transaction JWS using Apple's certificate-chain verifier.

The processor handles `SUBSCRIBED`, `DID_CHANGE_RENEWAL_STATUS`, `DID_CHANGE_RENEWAL_PREF`, `DID_FAIL_TO_RENEW`, `DID_RECOVER`, `DID_RENEW`, `GRACE_PERIOD_EXPIRED`, `EXPIRED`, `REFUND`, `REFUND_REVERSED`, and `REVOKE` after verifying the outer notification JWS and nested transaction and renewal JWS values. It checks consistency between notification type and signed subscription status, uses the signed grace-period expiry when applicable, and keeps renewal preference separate from entitlement state. `TEST` notifications are acknowledged. Unsupported notification types are acknowledged but ignored. The original transaction must already be linked to an organization by a verified purchase; otherwise processing returns a retryable service error. The resolver and persistence RPC are service-role-only. Raw notification and transaction JWS values are never stored or logged.

### Recover a missed server notification

`POST /v1/billing/apple/recover`

Requires an authenticated organization owner or admin. Request defaults to a non-mutating dry run:

```json
{
  "organization_id": "00000000-0000-4000-8000-000000000000",
  "original_transaction_id": "2000000123450000",
  "dry_run": true
}
```

The response reports the verified state without changing the subscription. After reviewing the result, an owner/admin can explicitly repeat the request with `dry_run: false` to persist the reconciliation through the idempotent billing RPC. There is no scheduled recovery worker in this change.

The backend first resolves the original transaction ID through the service-role-only organization binding RPC. It rejects the request unless that exact subscription is already linked to the authenticated organization. It then:

1. Fetches the complete App Store Server API transaction history using revision pagination (bounded to 20 pages), verifying every signed transaction JWS with the configured Apple verifier.
2. Fetches refund history (also bounded to 20 pages), verifies every returned transaction JWS, and confirms that refund entries refer to transactions in the verified subscription history.
3. Fetches the current subscription status snapshot, verifies its transaction JWS and renewal-info JWS independently, and requires the current transaction to appear in the verified history.
4. Checks the original transaction ID, organization `appAccountToken`, bundle ID, environment, transaction identifiers, and signed provider timestamps before building the provider-neutral entitlement event.
5. Applies the verified snapshot only when the caller explicitly sends `dry_run: false`, through the existing idempotent RPC and its monotonic `apple_last_event_at` guard.

The recovery maps Apple's status values to DANG states: active, expired, billing retry (`past_due`), billing grace period (`grace_period`), and revoked (`canceled`). It uses Apple's signed grace-period expiry when applicable and preserves auto-renew preference separately from entitlement status. Upgraded history rows are verified and retained for chain validation, while the current signed transaction determines the active product/plan. A current transaction that conflicts with verified refund history fails closed; an active current snapshot with no current refund entry supports Apple's refund-reversed/current-active state. Missing, duplicate, mismatched, incomplete, cyclic, or over-limit pagination data fails closed.

The history and refund page limits are safety bounds, not a substitute for a later scheduled reconciliation worker. This change adds only operator-triggered recovery; it does not create or activate a scheduled worker.

### Server API credentials

Recovery requires an App Store Connect **In-App Purchase** API key, in addition to the Apple root certificates used by the signed-data verifier:

- `APPLE_API_KEY_ID`: App Store Connect key ID.
- `APPLE_ISSUER_ID`: App Store Connect issuer ID.
- `APPLE_API_PRIVATE_KEY`: the PEM contents of the private `.p8` key, stored only in the server's secret manager.
- `APPLE_BUNDLE_ID`, `APPLE_APP_STORE_ENVIRONMENT`, and `APPLE_ROOT_CERTIFICATES_BASE64_JSON`: the same app identity and trust configuration used by StoreKit JWS verification.

Use environment-matched Sandbox credentials and test subscriptions for Sandbox validation. Never commit the private key, return it to mobile clients, or include it in logs.

## Configuration

- `APPLE_BUNDLE_ID`: exact App Store bundle identifier.
- `APPLE_APP_STORE_ENVIRONMENT`: `Sandbox` or `Production`.
- `APPLE_APP_APPLE_ID`: required for Production.
- `APPLE_ROOT_CERTIFICATES_BASE64_JSON`: JSON array of base64-encoded DER Apple root certificates. Use Apple-published root certificates only.

Install the optional dependency with `pip install '.[apple_iap]'`.

## Explicit release limitations

The implementation includes StoreKit activation, Notifications V2 lifecycle reconciliation, and an operator-triggered transaction-history/refund-history recovery report with explicit opt-in persistence. It does not include a scheduled recovery worker, App Store Connect product synchronization, or live Sandbox acceptance evidence. These remain release gates; do not treat Apple billing as production-verified until credentials, product mappings, and the full Sandbox scenarios pass.

No Apple production purchase, App Store Connect configuration, canonical database migration, merge, or deployment is performed by this code change.
