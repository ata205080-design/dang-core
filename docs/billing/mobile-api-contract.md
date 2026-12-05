# Mobile Billing API Contract

This document describes the authenticated billing endpoints intended for the DingDang client.
It is an implementation contract, not a claim that Google Play production billing is enabled.

## Authentication and tenant scope

- Send the current Supabase user access token as `Authorization: Bearer <access-token>`.
- Every endpoint verifies the user and active membership for the requested organization.
- Read endpoints are available to active organization members.
- Purchase activation is restricted to organization owners and admins.
- Never use a service-role key in the mobile client.
- Never persist or log the raw Google Play purchase token in the client backend.
- The server verifies purchase tokens with Google Play before changing entitlements.

## Read active plans

`GET /v1/billing/plans`

Requires a valid user access token. The endpoint returns active plans only, using the caller's user-scoped database token and the billing plan RLS policy.

Example response:

```json
{
  "plans": [
    {
      "id": "00000000-0000-4000-8000-000000000002",
      "code": "pro-monthly",
      "name": "Pro Monthly",
      "currency": "EUR",
      "interval": "month",
      "price_minor": 1299,
      "included_usage": {
        "model_input": 100000
      },
      "features": {
        "rag": true,
        "tools": true
      },
      "google_play_product_id": "configured-play-product-id",
      "apple_product_id": "configured-app-store-product-id"
    }
  ]
}
```

- The catalog contains no inactive plans.
- `price_minor` is an integer in the currency's minor unit; use the returned currency for localized formatting.
- `interval` is `month`, `year` or `one_time`.
- `google_play_product_id` is deployment-configured and may be null until the Android Play product is created and mapped. The client must not invent or hard-code a product ID.
- `apple_product_id` is deployment-configured and may be null until the App Store Connect product is created and mapped. The iOS client must not invent or hard-code a product ID.
- `code` is the internal plan code; it is not a substitute for `google_play_product_id`.

## Read current subscription

`GET /v1/billing/subscriptions/{organization_id}`

Returns the latest subscription for the authenticated organization.

Example response when a subscription exists:

```json
{
  "organization_id": "00000000-0000-4000-8000-000000000000",
  "subscription": {
    "id": "00000000-0000-4000-8000-000000000001",
    "plan_id": "00000000-0000-4000-8000-000000000002",
    "provider": "google_play",
    "status": "active",
    "currency": "EUR",
    "current_period_start": "2026-11-27T00:00:00+00:00",
    "current_period_end": "2026-12-27T00:00:00+00:00",
    "cancel_at_period_end": false,
    "created_at": "2026-11-27T00:00:00+00:00",
    "updated_at": "2026-11-27T00:00:00+00:00",
    "plan": {
      "id": "00000000-0000-4000-8000-000000000002",
      "code": "configured-plan-code",
      "name": "Configured plan",
      "interval": "month",
      "price_minor": 999,
      "currency": "EUR"
    }
  }
}
```

When no subscription exists, `subscription` is `null`.

Provider subscription identifiers, purchase tokens, service credentials and provider payloads are not part of this response. The API explicitly projects allowed fields.

## Read billing history

`GET /v1/billing/ledger/{organization_id}?limit=50&offset=0`

- `limit`: 1ÃÂÃÂÃÂÃÂ¢ÃÂÃÂÃÂÃÂÃÂÃÂÃÂÃÂ100, defaults to 50.
- `offset`: 0ÃÂÃÂÃÂÃÂ¢ÃÂÃÂÃÂÃÂÃÂÃÂÃÂÃÂ10000, defaults to 0.
- Entries are ordered newest first by creation time and ID.
- `has_more` indicates whether another page exists.
- When `has_more` is true, request the returned `next_offset`.

Example response:

```json
{
  "organization_id": "00000000-0000-4000-8000-000000000000",
  "entries": [
    {
      "id": "00000000-0000-4000-8000-000000000003",
      "entry_type": "charge",
      "amount_minor": 999,
      "currency": "EUR",
      "source_type": "usage",
      "description": "Usage charge",
      "created_at": "2026-11-27T10:00:00+00:00"
    }
  ],
  "limit": 50,
  "offset": 0,
  "has_more": false,
  "next_offset": null
}
```

Amounts are integer minor currency units. Format them using the returned currency and its currency-specific decimal exponent; do not assume every currency has two decimal places.

## Prepare Google Play account binding

`GET /v1/billing/google-play/account-binding/{organization_id}`

The endpoint returns a deterministic SHA-256 opaque organization binding. Set this value as Google Play Billing's `obfuscatedAccountId` when constructing `BillingFlowParams`. Do not substitute an email, phone number, user name, or raw organization ID.

The backend checks the value returned in Google Play's `externalAccountIdentifiers.obfuscatedExternalAccountId` against the authenticated organization before granting an entitlement. RTDN processing resolves the already-linked purchase to its organization and repeats the same verification before applying a state change.

## Activate a Google Play purchase

`POST /v1/billing/google-play/purchases`

Requires an owner or admin role.

Request:

```json
{
  "organization_id": "00000000-0000-4000-8000-000000000000",
  "package_name": "<configured-android-package-name>",
  "product_id": "<configured-google-play-product-id>",
  "purchase_token": "<short-lived-purchase-token>"
}
```

The package name and product ID are deployment configuration. They are deliberately not hard-coded while the Android application is under development.

The Android client must first set the returned obfuscated account ID on the Play Billing purchase flow. The server verifies the purchase with Google Play, checks that binding against the authenticated organization, and persists the verified state idempotently.

The server acknowledges a purchase only after persistence and only when the verified state grants an entitlement. A `PENDING` purchase remains pending: it grants no paid access and is not acknowledged until Google Play reports that the payment has completed. Already-acknowledged purchases are not acknowledged again.

Google Play acknowledgement conflicts and transient failures (including concurrent-update responses, rate limits and server errors) receive bounded retries. If acknowledgement still cannot complete, the API reports a retryable error; submitting the same purchase again safely replays the entitlement and retries acknowledgement. The raw purchase token must remain transient and must not be placed in analytics, logs, crash reports or application storage.

## Record usage

`POST /v1/billing/usage`

Requires an authenticated active organization member. The client submits usage quantity and category; it must not submit a price or currency. The server resolves pricing and writes usage and ledger entries atomically.

## Error contract

| HTTP status | Meaning |
|---|---|
| 401 | Missing, invalid or expired user access token |
| 403 | User is not an active member, or lacks owner/admin role for purchase activation |
| 409 | Idempotency or purchase-to-organization conflict |
| 422 | Invalid request or Google Play purchase rejected |
| 502 | Identity, billing or provider dependency unavailable |
| 503 | Billing configuration is not available |

## Client behavior

- Treat the server's subscription status and expiry as authoritative.
- Refresh subscription state after purchase flow completion and on app resume.
- Do not unlock paid features from a local Play purchase callback alone.
- Display pending states as pending; do not present them as active or unlock paid features until the server reports an entitlement-granting state.
- Do not acknowledge a pending purchase in the client; the backend acknowledges it only after payment completion and entitlement persistence.
- Explain cancellation-at-period-end using the returned flag and current period end.
- For billing history, preserve the integer amount and currency until localized formatting.
- Handle `subscription: null` as a normal new-account state.
- Do not infer that Google Play purchase activation is production-ready until the Play Console package/product configuration, service-account permissions, RTDN Pub/Sub OIDC delivery and end-to-end sandbox tests are configured and verified.

## Apple StoreKit 2 subscriptions

The iOS client uses StoreKit 2 In-App Purchase for DANG digital subscriptions (not Apple Pay). It first requests `GET /v1/billing/apple/account-binding/{organization_id}` as an organization owner/admin and supplies the returned `app_account_token` as StoreKit `appAccountToken`. After purchase, it sends the transaction `jwsRepresentation` to `POST /v1/billing/apple/purchases` in `signed_transaction_jws`. The backend verifies the JWS with Apple's official server library and persists only a SHA-256 digest. The product must be mapped through `billing_plans.apple_product_id`.

App Store Server Notifications V2 reconciliation is implemented in the backend. If notifications are missed, an authenticated organization owner or admin can call `POST /v1/billing/apple/recover` with the already-linked `original_transaction_id`. Recovery defaults to `dry_run: true` and does not mutate entitlements; after reviewing the verified report, an owner/admin may explicitly set `dry_run: false` to persist the idempotent reconciliation. The backend checks the existing organization binding, fetches and verifies all paginated transaction-history and refund-history JWS entries, then verifies Apple's current signed subscription-status and renewal snapshot. It validates tenant/app identity and uses the existing monotonic provider-event timestamp guard. Pagination is bounded; incomplete or inconsistent history fails closed. Upgraded history entries are verified, and current refund-history conflicts are rejected. Recovery requires server-only `APPLE_API_KEY_ID`, `APPLE_ISSUER_ID`, and `APPLE_API_PRIVATE_KEY` credentials in addition to the StoreKit verifier configuration. It does not create new bindings or run on a schedule. App Store Connect product synchronization and real Sandbox end-to-end verification remain release gates; do not treat Apple billing as production-ready until those gates pass.

## Current release boundary

The API and tests are being developed on `feature/tool-execution-core`. This contract does not authorize a production deployment, Supabase production migration, Google Play production purchase, or a claim of legal or store-policy compliance.


## Account deletion

- `POST /v1/privacy/account-deletion` records a deletion request for the authenticated user and returns HTTP 202 with a request ID.
- `GET /v1/privacy/account-deletion` returns the latest status for the authenticated user.
- These endpoints do not require an organization ID; account deletion is a user-level privacy operation.
- A repeated request while one is already `requested` or `processing` returns the existing request.
- The app should show the request ID and current status. It must not claim that the account has already been erased when the API returns `requested`.
- Final erasure is performed only by a trusted backend worker after applying the documented legal-retention and processor-deletion rules. A public HTTPS deletion page and in-app UI are separate release requirements.
