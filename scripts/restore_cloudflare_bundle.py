#!/usr/bin/env python3
"""Restore a captured Cloudflare multipart source snapshot to a safe directory."""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "deploy/cloudflare/test-gateway/bundle-2026-11-28.json"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "deploy/cloudflare/test-gateway/restored",
        help="destination directory for restored multipart files",
    )
    args = parser.parse_args()

    payload = json.loads(BUNDLE.read_text(encoding="utf-8"))
    files = payload.get("files")
    if not isinstance(files, list) or payload.get("partCount") != len(files):
        raise SystemExit("Invalid Cloudflare bundle manifest")

    output = args.output.resolve()
    seen: set[str] = set()
    for item in files:
        relative = PurePosixPath(item.get("path", ""))
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise SystemExit(f"Unsafe bundle path: {relative}")
        name = relative.as_posix()
        if name in seen:
            raise SystemExit(f"Duplicate bundle path: {name}")
        seen.add(name)

        content = item.get("content")
        if not isinstance(content, str) or len(content) != item.get("bytes"):
            raise SystemExit(f"Invalid content or byte count for {name}")

        target = (output / Path(*relative.parts)).resolve()
        if output not in target.parents:
            raise SystemExit(f"Bundle path escapes destination: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")

    if "worker.js" not in seen:
        raise SystemExit("Bundle does not contain worker.js")
    print(f"Restored {len(files)} files to {output}")


if __name__ == "__main__":
    main()
