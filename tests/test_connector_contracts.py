from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import ValidationError

from dang.tools.connector_contracts import ConnectorManifest


ORG_ID = UUID("2f4a6e8c-1b3d-4a5f-8c7e-9d0a1b2c3d4e")


def _api_manifest(**overrides) -> dict:
    payload = {
        "manifest_version": "1.0",
        "connector_id": "slack.messages",
        "connector_version": "1.0.0",
        "provider": "slack",
        "protocol": "api",
        "transport": "https",
        "organization_id": ORG_ID,
        "scope": "organization",
        "endpoint_url": "https://slack.com/api/chat.postMessage",
        "allowed_hosts": {"slack.com"},
        "http_method": "POST",
        "secret_ref": "secret://org/connector/slack",
        "granted_scopes": {"chat:write"},
        "approval_required": True,
    }
    payload.update(overrides)
    return payload


def test_connector_manifest_accepts_scoped_api_connector() -> None:
    manifest = ConnectorManifest.model_validate(_api_manifest())

    assert manifest.provider.value == "slack"
    assert manifest.organization_id == ORG_ID
    assert manifest.http_method == "POST"
    assert manifest.secret_ref == "secret://org/connector/slack"
    assert manifest.approval_required is True


def test_connector_manifest_accepts_mcp_streamable_http() -> None:
    payload = _api_manifest(
        connector_id="telegram.mcp",
        provider="telegram",
        protocol="mcp",
        transport="mcp_streamable_http",
        endpoint_url="https://mcp.example.com/rpc",
        allowed_hosts={"mcp.example.com"},
        http_method=None,
        mcp_server_name="telegram-workspace",
        mcp_tool_name="send_message",
    )

    manifest = ConnectorManifest.model_validate(payload)
    assert manifest.protocol.value == "mcp"
    assert manifest.mcp_tool_name == "send_message"


def test_connector_manifest_accepts_existing_n8n_workflow_reference_without_url() -> None:
    payload = _api_manifest(
        connector_id="instagram.n8n",
        provider="instagram",
        protocol="n8n",
        transport="n8n_webhook",
        endpoint_url=None,
        allowed_hosts=set(),
        http_method=None,
        n8n_workflow_id="workflow-123",
    )

    manifest = ConnectorManifest.model_validate(payload)
    assert manifest.protocol.value == "n8n"
    assert manifest.n8n_workflow_id == "workflow-123"


@pytest.mark.parametrize(
    "overrides",
    [
        {"endpoint_url": "http://slack.com/api/chat.postMessage"},
        {"endpoint_url": "https://user:password@slack.com/api/chat.postMessage"},
        {"endpoint_url": "https://slack.com:8443/api/chat.postMessage"},
        {"endpoint_url": "https://slack.com/api/chat.postMessage?token=secret"},
        {"endpoint_url": "https://evil.example/api", "allowed_hosts": {"slack.com"}},
        {"endpoint_url": "https://127.0.0.1/admin", "allowed_hosts": {"127.0.0.1"}},
        {"allowed_hosts": {"169.254.169.254"}},
        {"allowed_hosts": {"service.internal"}},
        {"secret_ref": "plaintext-secret-value"},
        {"http_method": "TRACE"},
        {"timeout_seconds": 0},
    ],
)
def test_connector_manifest_rejects_unsafe_api_config(overrides: dict) -> None:
    with pytest.raises(ValidationError):
        ConnectorManifest.model_validate(_api_manifest(**overrides))


def test_connector_manifest_rejects_protocol_target_confusion() -> None:
    with pytest.raises(ValidationError, match="cannot define MCP or n8n targets"):
        ConnectorManifest.model_validate(_api_manifest(n8n_workflow_id="unexpected"))


def test_connector_manifest_rejects_enabled_custom_connector() -> None:
    with pytest.raises(ValidationError, match="separately reviewed"):
        ConnectorManifest.model_validate(_api_manifest(provider="custom", enabled=True))


def test_connector_manifest_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ConnectorManifest.model_validate(_api_manifest(access_token="must-not-be-stored"))


def test_connector_manifest_normalizes_host_and_http_method() -> None:
    manifest = ConnectorManifest.model_validate(
        _api_manifest(allowed_hosts={"SLACK.COM."}, http_method="post")
    )
    assert manifest.allowed_hosts == {"slack.com"}
    assert manifest.http_method == "POST"
