from __future__ import annotations

import os


def require_egress_policy_acknowledgement() -> None:
    """Require operator attestation before enabling remote tool integrations.

    This is a startup gate, not a network enforcement mechanism. The deployment
    must independently enforce destination/IP policy at connection time.
    """
    value = os.getenv("DANG_EGRESS_POLICY_ENFORCED", "false").strip().lower()
    if value != "true":
        raise RuntimeError(
            "Remote tool integrations require DANG_EGRESS_POLICY_ENFORCED=true "
            "after connection-time egress controls are deployed and verified"
        )
