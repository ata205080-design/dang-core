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

The first reconciliation slice processes `SUBSCRIBED`, `DID_RENEW`, `EXPIRED`, `REFUND`, and `REVOKE`. `TEST` notifications are acknowledged. Other notification types are acknowledged but ignored until their entitlement semantics are implemented. The original transaction must already be linked to an organization by a verified purchase; otherwise processing returns a retryable service error. The resolver and persistence RPC are service-role-only. Raw notification and transaction JWS values are never stored or logged.

## Configuration

- `APPLE_BUNDLE_ID`: exact App Store bundle identifier.
- `APPLE_APP_STORE_ENVIRONMENT`: `Sandbox` or `Production`.
- `APPLE_APP_APPLE_ID`: required for Production.
- `APPLE_ROOT_CERTIFICATES_BASE64_JSON`: JSON array of base64-encoded DER Apple root certificates. Use Apple-published root certificates only.

Install the optional dependency with `pip install '.[apple_iap]'`.

## Explicit release limitations

This is an initial activation and limited notification-reconciliation slice. Full reconciliation of billing retry/grace periods, renewal preference and auto-renew status changes, transaction-history recovery, and App Store Connect product synchronization remain release gates. The notification endpoint must not be treated as complete lifecycle coverage until all Apple notification types that affect entitlement are implemented and real Sandbox end-to-end tests pass.

No Apple production purchase, App Store Connect configuration, canonical database migration, merge, or deployment is performed by this code change.
