# n8n workflow snapshots

Captured from the DANG n8n project on 2026-11-28.

## Inventory

- 102 workflows in the live project inventory.
- 102 unique workflow IDs exported.
- All 102 were observed inactive during capture.
- 11 JSON batch files contain the full set of workflow definitions.
- `workflows/manifest-all-2026-11-28.json` is the consolidated inventory and batch index.
- Credential objects are omitted; sensitive-key values and token-like literals are redacted.

## Restore into a disposable n8n project

1. Create a disposable n8n project with a compatible n8n version.
2. Import each `core-workflows*.json` batch file. Keep every imported workflow inactive.
3. Recreate credentials out of band. Use the node credential type and credential reference names as guidance; never copy secrets from Git.
4. Reconcile child-workflow references, project IDs, environment variables, webhook URLs, and external resource IDs.
5. Inspect each workflow's nodes, connections, expressions, and error paths.
6. Run only safe test fixtures against test services.
7. Do not publish or activate imported workflows without a separate explicit release approval.

## Important limitations

These are workflow-definition snapshots, not a full n8n instance backup. They do not contain:
- credential definitions or secret values;
- n8n users, roles, memberships, or project configuration;
- instance and project variables / environment variables;
- execution history, binary execution data, or audit history;
- external service state or database contents.

The snapshot preserves workflow JSON structure, node parameters, connections, workflow settings, tags, IDs, and observed version metadata. It does not guarantee that workflows can be run immediately after import. Rebuild external references and validate in a disposable project first.

## Credential references

A sanitized credential-reference inventory is stored under `credentials/`:
- `credentials/manifest-all-2026-11-28.json`
- 12 per-batch reference files
- Two consolidated index parts

It covers all 102 workflows and records 18 node-to-credential references across the observed credential types. Only credential type, instance-specific ID and display name are included. No credential definitions or secret values are present. Recreate credentials out of band and remap node references when importing into another n8n instance.
