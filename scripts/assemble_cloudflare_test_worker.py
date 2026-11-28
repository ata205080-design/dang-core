"""Assemble the captured Cloudflare source with the current PR-branch overlays.

This creates a local test deployment directory only. It never deploys a Worker.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "deploy" / "cloudflare" / "test-gateway"
RESTORE = ROOT / "scripts" / "restore_cloudflare_bundle.py"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=SOURCE / "assembled",
        help="destination for the reconstructed Worker source",
    )
    args = parser.parse_args()

    output = args.output.resolve()
    if output in {ROOT.resolve(), SOURCE.resolve()}:
        raise SystemExit("Refusing to assemble over the repository or source snapshot")

    subprocess.run(
        [sys.executable, str(RESTORE), "--output", str(output)],
        check=True,
    )

    # The multipart bundle is the immutable live-source capture. Overlay only
    # the reviewed PR entrypoint/config; preserve all captured local modules.
    for name in ("worker.js", "wrangler.toml", ".dev.vars.example", "README.md"):
        shutil.copy2(SOURCE / name, output / name)

    worker = (output / "worker.js").read_text(encoding="utf-8")
    config = (output / "wrangler.toml").read_text(encoding="utf-8")
    if 'if(url.pathname==="/v1/gateway/verify")' not in worker:
        raise SystemExit("PR Worker overlay is missing the HMAC verification route")
    if "export class GatewayReplayGuard extends DurableObject" not in worker:
        raise SystemExit("PR Worker overlay is missing the replay Durable Object")
    import tomllib
    parsed_config = tomllib.loads(config)
    expected_bindings = [{"name": "DANG_REPLAY", "class_name": "GatewayReplayGuard"}]
    expected_migrations = [{"tag": "v1", "new_sqlite_classes": ["GatewayReplayGuard"]}]
    if parsed_config.get("durable_objects", {}).get("bindings") != expected_bindings:
        raise SystemExit("Wrangler overlay is missing the Durable Object binding")
    if parsed_config.get("migrations") != expected_migrations:
        raise SystemExit("Wrangler overlay is missing the SQLite Durable Object migration")
    if not (output / "src" / "cf.js").is_file():
        raise SystemExit("Captured Worker dependency src/cf.js is missing")
    if (output / ".dev.vars").exists():
        raise SystemExit("Refusing to include local secret values in assembled output")

    print(f"Assembled {output} from the captured bundle plus reviewed PR overlays.")
    print("No Cloudflare deployment or remote setting change was performed.")


if __name__ == "__main__":
    main()
