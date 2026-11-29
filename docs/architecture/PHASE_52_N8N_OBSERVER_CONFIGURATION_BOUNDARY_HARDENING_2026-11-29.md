# Phase 52 — n8n Observer Configuration Boundary Hardening

## Status: source-only hardening; runtime unchanged

### Finding

The existing read-only n8n observer required an HTTPS-prefixed URL and a non-empty API key, but it did not reject URL userinfo, query strings, fragments, malformed ports, whitespace, or multiline API-key values. Those malformed configuration values could cause credentials to be sent to an unintended authority or produce ambiguous request targets.

### Change

The observer now:
- parses the configured base URL and requires HTTPS plus a hostname;
- rejects URL username/password fields, query strings, fragments, and whitespace;
- validates that an explicitly supplied port is syntactically valid;
- rejects blank or CR/LF-containing API keys;
- continues to support a configured HTTPS base path for reverse-proxy deployments;
- retains the existing read-only GET, API-key header, timeout, and redirect-disabled behavior.

Regression tests cover unsafe URL forms and multiline/blank API keys.

### Safety boundary

- No live n8n endpoint was contacted.
- No n8n workflow was edited, executed, or published.
- No secrets or runtime configuration were read or changed.
- No Supabase migration was applied.
- No recovery batch, scheduler, Cloudflare Worker, or deployment was changed.
- Tests have not been executed; this is source-level hardening only.
