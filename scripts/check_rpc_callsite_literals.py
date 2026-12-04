from __future__ import annotations

import argparse
from pathlib import Path

from dang.database.rpc_callsite_lint import scan_rpc_callsite_literals


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()

    calls, violations = scan_rpc_callsite_literals(args.repo_root)
    if violations:
        for violation in violations:
            print(
                f"ERROR {violation.path}:{violation.line} "
                f"({violation.function}): {violation.reason}"
            )
        print(f"RPC callsite literal gate failed: {len(violations)} violation(s).")
        return 1

    names = sorted({call.name for call in calls})
    print(
        f"RPC callsite literal gate passed: {len(calls)} callsite(s), "
        f"{len(names)} unique RPC name(s), no dynamic RPC dispatch."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
