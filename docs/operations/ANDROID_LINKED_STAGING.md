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

## Android in-app pilot entry
Use a debug build of the existing DANG Android app. The Gemini control on the
Assistant opens the pilot only when:
- All four build settings are supplied: `DANG_PILOT_API_ORIGIN` (the linked
  HTTPS FastAPI origin, not the public demo), `DANG_PILOT_SUPABASE_PUBLISHABLE_KEY`,
  `DANG_PILOT_FIREBASE_PROJECT_ID`, and `DANG_PILOT_ORGANIZATION_ID`.
- The Firebase SDK is initialized to that isolated Firebase project, and the
  selected Firebase workspace is the assigned UUID-backed staging organization.
- Supabase sign-in succeeds against the dedicated staging project and the
  mobile session endpoint verifies that the Supabase and Firebase users match.

Use only non-production test users. The app never embeds passwords, Firebase
Admin credentials, Gemini keys, or a Supabase service credential. The pilot
keeps access tokens in memory, rechecks pairing before protected operations,
and clears the session and stops audio on navigation/backgrounding. Release
builds do not expose the pilot entry. Before shipping a final release, test
pairing, two-user send/read, both voice models, and translation on a physical
phone against the isolated server. The public demo Worker cannot perform those
tests.

### Staging identity resolver
`deploy/staging/mobile_firebase_link_fixture.sql` adds a read-only server RPC
on the dedicated staging database. Its private table has no client write
or read grant. `verify_mobile_firebase_link_fixture.sql` rolls back all
synthetic rows and checks role permissions, exact matching, and revocation.
The route still separately verifies Firebase and active Supabase membership.
Do not import this fixture schema into production.
