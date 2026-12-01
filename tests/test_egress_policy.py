import pytest
from pydantic import ValidationError

from dang.tools.egress_policy import require_egress_policy_acknowledgement


def test_egress_policy_gate_is_closed_by_default(monkeypatch):
    monkeypatch.delenv("DANG_EGRESS_POLICY_ENFORCED", raising=False)
    monkeypatch.delenv("DANG_EGRESS_PROXY_URL", raising=False)
    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        require_egress_policy_acknowledgement()


def test_egress_policy_gate_requires_explicit_proxy(monkeypatch):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    monkeypatch.delenv("DANG_EGRESS_PROXY_URL", raising=False)
    with pytest.raises(RuntimeError, match="DANG_EGRESS_PROXY_URL"):
        require_egress_policy_acknowledgement()


def test_egress_policy_gate_returns_explicit_proxy(monkeypatch):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", "http://127.0.0.1:3128")
    assert require_egress_policy_acknowledgement() == "http://127.0.0.1:3128"


@pytest.mark.parametrize(
    "proxy_url",
    [
        "ftp://proxy.internal:3128",
        "http://proxy.internal",
        "http://user:password@proxy.internal:3128",
        "http://proxy.internal:3128/path",
        "http://proxy.internal:3128/?next=host",
        "http://proxy.internal:3128/#fragment",
    ],
)
def test_egress_policy_gate_rejects_unsafe_proxy_urls(monkeypatch, proxy_url):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", proxy_url)
    with pytest.raises(RuntimeError, match="DANG_EGRESS_PROXY_URL"):
        require_egress_policy_acknowledgement()


@pytest.mark.parametrize("value", ["1", "yes", "TRUE-ish", ""])
def test_egress_policy_gate_rejects_ambiguous_attestation(monkeypatch, value):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", value)
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", "http://127.0.0.1:3128")
    with pytest.raises(ValidationError, match="Boolean settings must be exactly true or false"):
        require_egress_policy_acknowledgement()


def test_egress_policy_gate_accepts_validated_settings_over_environment(
    monkeypatch,
) -> None:
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "false")
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", "http://invalid.example")
    assert require_egress_policy_acknowledgement(
        enforced=True,
        proxy_url="http://127.0.0.1:3128",
    ) == "http://127.0.0.1:3128"


def test_explicit_disabled_egress_setting_overrides_environment(monkeypatch) -> None:
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", "http://127.0.0.1:3128")
    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        require_egress_policy_acknowledgement(
            enforced=False,
            proxy_url="http://127.0.0.1:3128",
        )
