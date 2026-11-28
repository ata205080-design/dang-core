# DANG test gateway source snapshot

Captured from Cloudflare Workers script content API on 2026-11-28.

## Authoritative source export

- `bundle-2026-11-28.json` contains the complete multipart response: 16 files, including `worker.js` and 15 bundled modules.
- `worker.js` is also mirrored at this directory root for convenient inspection.
- `wrangler.toml` is a test-only configuration snapshot.
- `bundle-2026-11-28.json` is the authoritative full source snapshot; do not use the entrypoint mirror alone as a complete source bundle.

Restore the multipart files to a local working directory:

```bash
python scripts/restore_cloudflare_bundle.py --output /tmp/dang-gateway-test-source
```

Then inspect imports, dependencies, license notices, compatibility settings, and bindings before any build or deployment.

## Known blockers

- Worker is test-only and currently trusts a Neon Auth issuer/JWKS endpoint, not the canonical Supabase Auth authority.
- Hyperdrive binding points to the test database.
- Requests target an n8n `webhook-test` endpoint.
- The security context currently includes an empty roles array and null department ID; tenant membership/RBAC must be implemented and verified.
- The multipart export does not include package.json, lockfile, source maps, build configuration, or third-party license metadata. The bundled `src/*.js` files include dependency implementation code; identify exact package/version and retain its license before redistributing or rebuilding.
- Secrets are not included in the export or Wrangler configuration.

This snapshot is for audit/recovery only. It is not production-ready and must not be deployed until all blockers are resolved and end-to-end tenant isolation tests pass.

## Next architecture step
The Supabase Auth migration and tenant-membership trust flow is documented in `docs/CLOUDFLARE_GATEWAY_SUPABASE_AUTH_PLAN.md`. It is a design artifact only; the captured Worker remains on Neon Auth/test DB and is not production-ready.
