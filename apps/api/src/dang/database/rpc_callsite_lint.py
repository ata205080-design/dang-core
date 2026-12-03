from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RpcCall:
    name: str
    path: str
    line: int


@dataclass(frozen=True)
class RpcCallsiteViolation:
    path: str
    line: int
    function: str
    reason: str


class _RpcCallVisitor(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.function_stack: list[str] = []
        self.calls: list[RpcCall] = []
        self.violations: list[RpcCallsiteViolation] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr in {"rpc", "_rpc"}:
            # The conversation store has one central dispatcher. Its callers
            # are checked separately and must pass literal RPC names.
            internal_dispatch = (
                self.path == "apps/api/src/dang/conversations/store.py"
                and self.function_stack
                and self.function_stack[-1] == "_rpc"
                and function.attr == "rpc"
            )
            if not internal_dispatch:
                first_argument = node.args[0] if node.args else None
                if first_argument is None:
                    self.violations.append(
                        RpcCallsiteViolation(
                            self.path, node.lineno, self.function_stack[-1] if self.function_stack else "<module>",
                            "RPC name must be supplied as a positional string literal",
                        )
                    )
                elif not isinstance(first_argument, ast.Constant) or not isinstance(first_argument.value, str):
                    self.violations.append(
                        RpcCallsiteViolation(
                            self.path, node.lineno, self.function_stack[-1] if self.function_stack else "<module>",
                            "dynamic RPC names are not allowed; use a fixed string literal",
                        )
                    )
                else:
                    self.calls.append(RpcCall(first_argument.value, self.path, node.lineno))
        self.generic_visit(node)


def analyze_rpc_source(source: str, path: str) -> tuple[tuple[RpcCall, ...], tuple[RpcCallsiteViolation, ...]]:
    visitor = _RpcCallVisitor(path)
    visitor.visit(ast.parse(source, filename=path))
    return tuple(visitor.calls), tuple(visitor.violations)


def scan_rpc_callsite_literals(repo_root: Path) -> tuple[tuple[RpcCall, ...], tuple[RpcCallsiteViolation, ...]]:
    source_root = repo_root / "apps" / "api" / "src"
    calls: list[RpcCall] = []
    violations: list[RpcCallsiteViolation] = []
    for path in sorted(source_root.rglob("*.py")):
        relative_path = path.relative_to(repo_root).as_posix()
        found_calls, found_violations = analyze_rpc_source(
            path.read_text(encoding="utf-8"),
            relative_path,
        )
        calls.extend(found_calls)
        violations.extend(found_violations)
    return tuple(calls), tuple(violations)


def main() -> int:
    repo_root = Path(__file__).resolve().parents[5]
    calls, violations = scan_rpc_callsite_literals(repo_root)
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
