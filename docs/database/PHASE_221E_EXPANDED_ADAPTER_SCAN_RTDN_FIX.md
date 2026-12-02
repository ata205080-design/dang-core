# Phase 221-E — Expanded Adapter Scan and Google Play RTDN Tenant Lookup Fix

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Starting parent: `652559ed01c926ec204989a13549b40849c419aa`

## Expanded review scope

A further 16 API modules were inspected, including:
- knowledge ingestion queue and worker,
- privacy deletion queue, factory and worker,
- Google Play subscription service and RTDN processor,
- conversation service,
- API route/dependency modules.

Together with the 15 modules in Phase 221-D, the focused review now covers 31 API Python modules. The reviewed modules expose 58 RPC call sites after the RTDN fix, plus Storage calls. This is still not the complete 135-file API source tree.

## Confirmed runtime defect

Before the fix, `GooglePlayRtdnProcessor` attempted to resolve a Google Play subscription's organization by calling:

- `select_many("organization_subscriptions", ...)`
- filters: `provider` and `provider_subscription_id`
- no `organization_id` filter, because the organization ID is exactly what the lookup must discover.

The shared `SupabaseRestClient.select_many` explicitly rejects every query without an `organization_id` filter. Therefore the production client raises `ValueError` before the RTDN processor can verify the purchase or persist the notification.

The existing RTDN processor unit fake implemented `select_many` without enforcing this invariant, so it did not reproduce the real client behavior. The test fake has been changed to exercise the new RPC path instead.

## Implemented correction

### New migration

`supabase/migrations/20261202160000_dang_google_play_rtdn_binding_lookup.sql`

Adds `public.resolve_google_play_subscription_binding(p_product_id text, p_provider_subscription_id text) returns uuid`.

Security properties:
- `SECURITY DEFINER` with fixed `search_path`.
- Requires `auth.role() = 'service_role'`.
- Validates both identifiers and their lengths.
- Resolves only a Google Play subscription joined to a billing plan whose configured product ID matches.
- Returns only the owning `organization_id`; it does not expose a subscription row or other tenant data.
- Revokes execution from `PUBLIC`, `anon`, and `authenticated`; grants execution only to `service_role`.

The existing unique provider/subscription binding used by the subscription lifecycle remains the uniqueness boundary. The existing final RTDN persistence RPC still rechecks the subscription/product binding before applying the event.

### Python correction

`apps/api/src/dang/billing/google_play_rtdn_processor.py` now calls the narrow lookup RPC instead of issuing an unscoped PostgREST table read. It rejects missing and malformed organization IDs before contacting Google Play.

### Tests updated

`tests/test_google_play_rtdn_processor.py` now:
- models the service-only binding lookup RPC,
- asserts the lookup uses product ID and provider subscription ID,
- asserts no user token is passed to the trusted worker lookup,
- asserts the subsequent event persistence call remains separate,
- asserts unlinked subscriptions stop before Google Play verification,
- updates terminal revoke/expire assertions for the additional lookup call.

## Additional observations

- Knowledge queue RPC names and argument keys match the inspected SQL definitions.
- Privacy queue lifecycle RPC names and payload keys match the migration definitions reviewed.
- Google Play subscription activation passes the eight-argument function signature introduced by the later billing migration.
- Google Play RTDN event application passes the eight-argument ordered-event signature, including Pub/Sub publish time.
- The RTDN lookup was the concrete mismatch found in this additional scope.

## Verification status

- Branch contents were fetched after the commits and the processor, test, and migration files were confirmed present.
- Latest branch head at report preparation: `bf5a920097d49ff7b941455aa3b2b08e4da44a3e`.
- PR #7 remains open, Draft, and unmerged, with base `feature/dang-core-google-audio-integration`.
- No workflow run was returned for the latest commit. No manual CI run was triggered.
- Python tests and SQL tests have **not** been executed in this session. The source change is implemented but remains unverified by runtime tests.

## Remaining gates

1. Run the focused RTDN processor unit test and the complete Python suite through the normal automatic CI path.
2. Replay the new migration on a disposable PostgreSQL 17/Supabase-compatible harness.
3. Test that service_role can resolve a matching product/subscription, while anon/authenticated/PUBLIC cannot execute the RPC.
4. Test no match, wrong product, malformed inputs, and a subscription already associated with a different organization.
5. Complete the remaining API Python tree scan and generated RPC argument/type/default comparison.
6. Continue grants, function-owner, extension and complete role/RLS validation before closing Phase 221.

No live Supabase project was contacted, no production migration was applied, and no deployment, merge, or worker activation occurred.
