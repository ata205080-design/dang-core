# Phase 41 — Account Deletion Safety and Global Storage Preflight Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only review of the account deletion API, resource manifest/adapters, worker/finalizer, and account deletion SQL migrations 20261127170000 through 20261128140000.

No code, SQL, user data, Auth identity, storage object, worker setting, CI, n8n, Cloudflare, or production configuration was changed. No tests were executed and no deletion worker was enabled.

## 1. Request and identity controls are present in source
- API authenticates the supplied Supabase access token through the configured identity provider.
- The request RPC derives auth.uid() server-side and is idempotent for one open request per user.
- Authenticated users cannot directly insert, update, or delete request rows after the write-guard migration; they use the RPC.
- Worker claim, lease renewal, retry, manual-review listing, and finalization functions are service_role-only.
- The executor checks preflight, inventories the complete manifest, blocks before destructive steps when any resource is blocked, verifies each mutation, then deletes the Auth identity.
- A two-phase finalization marker and recovery RPC cover the crash window after Auth deletion but before request completion.

These are meaningful source-level controls; no live worker execution was tested.

## 2. Concrete scope bug: unknown Storage ownership is counted globally
Both `inspect_account_deletion_preconditions` and the `storage_ownership` inventory count Storage objects whose `owner` and `owner_id` are both empty, without restricting the query to a DANG-owned bucket, a known application namespace, or objects otherwise attributable to the target user.

The resource is therefore marked blocked whenever any unknown-owner Storage object exists anywhere in the Supabase Storage schema. Since the count is global, an unrelated object's ownership ambiguity can prevent deletion of every user account.

This is fail-safe against deleting an object whose owner is unknown, but the scope is too broad for a per-user deletion preflight. It creates a cross-user availability dependency.

Safe correction design:
- Define the exact Storage buckets/namespaces DANG owns and is responsible for.
- Scope ownership inventory to those buckets/namespaces and any supported owner metadata variants.
- Keep objects with unknown ownership inside the DANG-controlled namespace as a blocker until resolved.
- Do not block DANG account deletion because of unrelated buckets or objects outside DANG's ownership boundary.
- Add tests with an unknown-owner object in a DANG bucket, an unrelated third-party bucket, and a known user-owned object.

## 3. Storage ownership metadata compatibility remains unproven
The SQL checks for either `owner` or `owner_id` column existence, then counts both through to_jsonb. It does not record which Storage schema/version is active or validate that the metadata semantics are comparable. A column existing but containing mixed/legacy values may produce false certainty or broad blocking.

Before a production repair, inspect the actual canonical Storage schema and known bucket inventory read-only, then test against the deployed Supabase Storage version. Do not infer the active owner semantics from source migrations alone.

## 4. Destructive operation ordering and recovery
The worker does a complete inventory before mutation and blocks if any item is marked `block`. Each mutation RPC repeats the preflight and rechecks current inventory/disposition/count, reducing race exposure. Mutations are bounded by the prior inventory count and verified afterward.

Organization creator/last-owner handoff, organization conversations, and user-owned/unknown Storage are deliberately retained or blocked rather than blindly deleted. Agent-run, audit-actor, and tenant-creator attribution is anonymized.

The Auth finalizer requires all resource outcomes to verify and writes the finalization marker under the current lease before deleting the Auth user. The recovery RPC completes requests whose Auth identity is already absent and whose finalization marker exists.

## 5. Additional validation still required
- Verify all resources in USER_DELETION_REQUIRED_RESOURCES have a corresponding SQL inventory/mutation/verification case.
- Confirm conversation/message cascades and retained organizational records against the authoritative baseline schema.
- Verify audit retention/legal basis and whether anonymized run metadata can contain indirect identifiers in nested JSON or text fields.
- Test lease expiry at every destructive boundary, including Auth deletion response timeout and recovery after Auth deletion.
- Test global Storage isolation: unrelated unknown-owner objects must not block unrelated DANG users after scope correction.
- Reconcile all migration source files with canonical schema before any forward-only SQL repair.

## Outcome
Account deletion has a careful manifest-driven, leased, verified and recoverable design in source. A concrete availability issue exists in Storage preflight: unknown-owner rows are counted globally rather than within DANG's owned storage boundary. No change was made because the actual canonical Storage schema and bucket ownership boundary must be confirmed first, and this operation is destructive and requires stronger testing.
