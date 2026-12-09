# Linked DANG Android staging

The mobile readiness route does not issue access tokens, link user accounts, or
grant membership. It verifies an active Supabase staff member for the exact
organization selected by Android. The optional paired mode requires separately
verified Firebase credentials as well and checks the existing one-to-one
database mapping. User-visible errors do not contain identities, tokens, or
Google/Supabase internals.

## Preconditions
- A dedicated non-production Supabase and Firebase project, a staging URL and
  an Android test device. Do not copy production keys or use a production
  service role on test devices.
- A reviewed Firebase linking schema and the existing server-only
  `resolve_firebase_supabase_user_id(text)` RPC. The audited candidate is
  `20261204100000_dang_firebase_membership_lifecycle.sql` on
  `feature/firebase-gemini-chat-first`, which depends on
  `20261203180000_dang_firebase_uid_membership_expansion.sql`. These migrations
  modify the membership model; don't replay them on the live database or
  assume they've already been applied. Verify alignment on disposable staging.
- Use the existing approved identity linking flow to provision and revoke test
  links. The probe does not create fallback mappings by email or accept a
  fixture token on a real stack.
- Install the `[mobile-auth]` extra, set the exact staging
  `DANG_FIREBASE_PROJECT_ID`, and configure an authorized Firebase Admin
  credential on the server for revocation/disabled-account checking. Use
  server-side secret configuration only. Keep both switches false until then.
- Enable `DANG_MOBILE_SESSION_ENABLED` and
  `DANG_MOBILE_REQUIRE_FIREBASE_LINK` only for isolated staging. Activate staff
  messaging separately after applying its independent SQL migrations on staging.

## Device verification
GET `/v1/mobile/session?organization_id=...` with a Supabase user access token
as `Authorization: Bearer ...` and a distinct Firebase user ID token as
`X-Firebase-ID-Token`. Never insert these into a URL or logs. Test same
Firebase/Supabase user (200 with `firebase_link_verified=true`), different pair
(403), revoked Firebase user (401), wrong organization (403), and missing
provider (503). Verify the existing app signs out/clears the session and sees
only its own organization. Repeat on a physical phone for text and all enabled
voice modes before issuing a final APK.
