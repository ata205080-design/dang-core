import pytest

from dang.tools.egress_policy import require_egress_policy_acknowledgement


def test_egress_policy_gate_is_closed_by_default(monkeypatch):
    monkeypatch.delenv("DANG_EGRESS_POLICY_ENFORCED", raising=False)
    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        require_egress_policy_acknowledgement()


def test_egress_policy_gate_accepts_explicit_operator_attestation(monkeypatch):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    require_egress_policy_acknowledgement()


@pytest.mark.parametrize("value", ["1", "yes", "TRUE-ish", ""])
def test_egress_policy_gate_rejects_ambiguous_values(monkeypatch, value):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", value)
    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        require_egress_policy_acknowledgement()
