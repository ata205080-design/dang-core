# n8n credential reference inventory

Captured from all 102 DANG workflows on 2026-11-28.

- 102 workflow IDs covered, 102 unique.
- 18 node-to-credential references recorded.
- Credential type, name, and instance-specific ID only.
- Credential definitions and secret values are deliberately excluded.

Use `manifest-all-2026-11-28.json` and the two `reference-index-part-*.json` files to recreate credentials in another n8n project. The source credential IDs are instance-specific and must not be reused as destination IDs. Recreate each credential manually/out-of-band, then remap the corresponding nodes. Never commit API keys, OAuth tokens, passwords, or webhook secrets.
