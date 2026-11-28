"""Validate sanitized DANG deployment snapshots without contacting live services."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / "deploy" / "n8n" / "workflows"
ALL_MANIFEST = WORKFLOW_DIR / "manifest-all-2026-11-28.json"
DB_SNAPSHOT = ROOT / "supabase" / "baseline" / "catalog-snapshot-2026-11-28.json"

SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}", re.IGNORECASE),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----"),
)
SENSITIVE_KEY = re.compile(
    r"(?:password|secret|api.?key|authorization|access.?token|refresh.?token|client.?secret)",
    re.IGNORECASE,
)


def walk(value: Any, path: str = "$"):
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            yield child_path, key, child
            yield from walk(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk(child, f"{path}[{index}]")


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    files = sorted(WORKFLOW_DIR.glob("core-workflows*.json"))
    if not files:
        fail("no n8n workflow export batches found")

    workflows = []
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            fail(f"invalid workflow export {path.relative_to(ROOT)}: {exc}")
        if not isinstance(payload, list):
            fail(f"{path.name} must contain a JSON array")
        workflows.extend(payload)

    ids = [item.get("id") for item in workflows if isinstance(item, dict)]
    if len(ids) != len(workflows) or any(not item for item in ids):
        fail("every workflow must be an object with a non-empty id")
    if len(set(ids)) != len(ids):
        fail("duplicate workflow IDs found across export batches")
    if any(item.get("active") is not False for item in workflows):
        fail("a workflow snapshot is active; deployment exports must remain inactive")

    try:
        manifest = json.loads(ALL_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"invalid consolidated n8n manifest: {exc}")
    if manifest.get("totalWorkflows") != len(workflows):
        fail("consolidated manifest count does not match exported workflow count")
    if manifest.get("uniqueWorkflowIds") != len(set(ids)):
        fail("consolidated manifest unique ID count does not match exports")
    manifest_ids = [item.get("id") for item in manifest.get("workflows", [])]
    if set(manifest_ids) != set(ids):
        fail("consolidated manifest workflow IDs do not match exported definitions")
    if manifest.get("duplicateIds"):
        fail("consolidated manifest reports duplicate workflow IDs")
    if manifest.get("allObservedInactive") is not True:
        fail("consolidated manifest does not confirm inactive workflow snapshots")
    if manifest.get("inventoryCount") != len(workflows):
        fail("live n8n inventory count does not match workflow exports")
    if manifest.get("inventoryAllInactive") is not True:
        fail("live n8n inventory contains active workflows")
    if manifest.get("unmatchedInventoryIds") or manifest.get("exportIdsMissingFromInventory"):
        fail("live n8n inventory and exported workflow IDs do not match")

    credential_dir = ROOT / "deploy" / "n8n" / "credentials"
    credential_batches = sorted(credential_dir.glob("reference-batch-*.json"))
    credential_workflows = []
    credential_reference_count = 0
    for path in credential_batches:
        try:
            credential_batch = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            fail(f"invalid n8n credential reference batch {path.name}: {exc}")
        batch_workflows = credential_batch.get("workflows")
        if not isinstance(batch_workflows, list):
            fail(f"{path.name} must contain a workflows array")
        credential_workflows.extend(batch_workflows)
        credential_reference_count += sum(len(item.get("credentials", [])) for item in batch_workflows)
    credential_manifest_path = credential_dir / "manifest-all-2026-11-28.json"
    try:
        credential_manifest = json.loads(credential_manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"invalid n8n credential manifest: {exc}")
    credential_ids = [item.get("workflowId") for item in credential_workflows]
    if len(credential_ids) != len(workflows) or len(set(credential_ids)) != len(workflows):
        fail("credential reference inventory must cover all unique workflows")
    if credential_manifest.get("uniqueCredentialReferenceWorkflowIds") != len(workflows):
        fail("credential manifest workflow count does not match live inventory")
    if credential_manifest.get("credentialReferenceCount") != credential_reference_count:
        fail("credential manifest reference count does not match batch files")
    if credential_manifest.get("credentialValuesIncluded") is not False:
        fail("credential values must never be included in repository exports")
    if credential_manifest.get("credentialDefinitionsIncluded") is not False:
        fail("n8n credential definitions must remain outside repository exports")
    credential_text = json.dumps(credential_workflows, ensure_ascii=False)
    for pattern in SECRET_PATTERNS:
        if pattern.search(credential_text):
            fail(f"secret-like value detected in n8n credential reference inventory: {pattern.pattern}")
    serialized = json.dumps(workflows, ensure_ascii=False)
    for pattern in SECRET_PATTERNS:
        if pattern.search(serialized):
            fail(f"secret-like value detected by pattern: {pattern.pattern}")
    for path, key, value in walk(workflows):
        if (
            SENSITIVE_KEY.search(key)
            and isinstance(value, str)
            and value not in ("[REDACTED]", "")
            and len(value) > 8
        ):
            fail(f"unredacted sensitive field at {path}")

    try:
        snapshot = json.loads(DB_SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"invalid Supabase catalog snapshot: {exc}")
    required = ("tables", "constraints", "indexes", "policies", "triggers", "functions", "grants")
    missing = [key for key in required if not isinstance(snapshot.get(key), list)]
    if missing:
        fail(f"Supabase catalog snapshot missing arrays: {', '.join(missing)}")
    if snapshot.get("metadata", {}).get("kind") != "read-only-live-catalog-snapshot":
        fail("Supabase snapshot is not labelled as a read-only catalog capture")
    for sequence in snapshot.get("sequences", []):
        if not isinstance(sequence.get("max_value"), str):
            fail("sequence max_value must be stored as a string to preserve bigint precision")
    candidate_path = ROOT / "supabase" / "baseline" / "generated-candidate-2026-11-28.sql"
    try:
        candidate_sql = candidate_path.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"missing generated Supabase baseline candidate: {exc}")
    if "9223372036854776000" in candidate_sql:
        fail("generated baseline contains a rounded bigint sequence bound")
    if re.search(r"(?im)^\s*GRANT\b.*\bON TABLE\b", candidate_sql):
        fail("generated baseline must not replay unreviewed live table grants")

    cloudflare_bundle_path = (
        ROOT / "deploy" / "cloudflare" / "test-gateway" / "bundle-2026-11-28.json"
    )
    try:
        cloudflare_bundle = json.loads(cloudflare_bundle_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"invalid Cloudflare source bundle: {exc}")
    bundle_files = cloudflare_bundle.get("files")
    if not isinstance(bundle_files, list) or cloudflare_bundle.get("partCount") != len(bundle_files):
        fail("Cloudflare source bundle part count does not match files")
    bundle_paths = [item.get("path") for item in bundle_files if isinstance(item, dict)]
    if len(bundle_paths) != len(bundle_files) or len(set(bundle_paths)) != len(bundle_paths):
        fail("Cloudflare source bundle has missing or duplicate paths")
    if "worker.js" not in bundle_paths:
        fail("Cloudflare source bundle is missing worker.js")
    worker_overlay_path = ROOT / "deploy" / "cloudflare" / "test-gateway" / "worker.js"
    try:
        worker_overlay = worker_overlay_path.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"missing Cloudflare PR Worker overlay: {exc}")
    captured_worker_source = next(item["content"] for item in bundle_files if item.get("path") == "worker.js")
    if not isinstance(captured_worker_source, str):
        fail("Cloudflare captured Worker entrypoint is not text")
    if 'if(url.pathname==="/v1/gateway/verify")' not in worker_overlay:
        fail("Cloudflare PR Worker overlay is missing the HMAC verification endpoint")
    if "export class GatewayReplayGuard extends DurableObject" not in worker_overlay:
        fail("Cloudflare PR Worker overlay is missing the Durable Object replay guard")
    if worker_overlay == captured_worker_source:
        fail("Cloudflare PR Worker overlay unexpectedly matches the immutable live-source capture")
    bundle_text = json.dumps(bundle_files, ensure_ascii=False)
    for pattern in SECRET_PATTERNS:
        if pattern.search(bundle_text):
            fail(f"secret-like value detected in Cloudflare bundle: {pattern.pattern}")
    for item in bundle_files:
        if not isinstance(item.get("content"), str) or len(item["content"]) != item.get("bytes"):
            fail(f"Cloudflare bundle content length mismatch: {item.get('path')}")
    print(
        "Deployment assets validated: "
        f"{len(files)} n8n batches, {len(workflows)} unique inactive workflows, {len(bundle_files)} Cloudflare modules, "
        f"{len(snapshot['tables'])} Supabase tables, "
        f"{len(snapshot['policies'])} RLS policies; no secret patterns detected."
    )


if __name__ == "__main__":
    main()
