from pathlib import Path

from dang.database.rpc_callsite_lint import (
    analyze_rpc_source,
    scan_rpc_callsite_literals,
)


def test_literal_rpc_name_is_accepted():
    calls, violations = analyze_rpc_source(
        'client.rpc("create_agent_conversation", {"p_user_id": user_id})',
        "apps/api/src/dang/example.py",
    )

    assert [call.name for call in calls] == ["create_agent_conversation"]
    assert violations == ()


def test_dynamic_rpc_name_is_rejected():
    calls, violations = analyze_rpc_source(
        "client.rpc(rpc_name, payload)",
        "apps/api/src/dang/example.py",
    )

    assert calls == ()
    assert len(violations) == 1
    assert "dynamic RPC names" in violations[0].reason


def test_dynamic_conversation_dispatch_is_allowed_only_inside_dispatcher():
    calls, violations = analyze_rpc_source(
        "def _rpc(self, rpc_name, payload):\n    return self._client.rpc(rpc_name, payload)\n",
        "apps/api/src/dang/conversations/store.py",
    )

    assert calls == ()
    assert violations == ()


def test_dynamic_name_at_conversation_callsite_is_rejected():
    calls, violations = analyze_rpc_source(
        "def send(self, rpc_name, payload):\n    return self._rpc(rpc_name, payload)\n",
        "apps/api/src/dang/conversations/store.py",
    )

    assert calls == ()
    assert len(violations) == 1


def test_repository_has_no_dynamic_rpc_call_sites():
    repo_root = Path(__file__).resolve().parents[1]
    calls, violations = scan_rpc_callsite_literals(repo_root)

    assert calls
    assert violations == ()
