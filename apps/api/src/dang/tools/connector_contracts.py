from __future__ import annotations

import ipaddress
from enum import StrEnum
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from dang.tools.contracts import StrictModel


class ConnectorProvider(StrEnum):
    SLACK = "slack"
    TELEGRAM = "telegram"
    INSTAGRAM = "instagram"
    CUSTOM = "custom"


class ConnectorProtocol(StrEnum):
    API = "api"
    MCP = "mcp"
    N8N = "n8n"


class ConnectorTransport(StrEnum):
    HTTPS = "https"
    MCP_STREAMABLE_HTTP = "mcp_streamable_http"
    N8N_WEBHOOK = "n8n_webhook"


class ConnectorScope(StrEnum):
    USER = "user"
    ORGANIZATION = "organization"


class ConnectorManifest(StrictModel):
    """
    Versioned, server-owned connector registration contract.

    Metadata only: it stores secret references, never credentials, and does
    not create a network client or execute a connector.
    """

    manifest_version: str = Field(pattern=r"^1\.[0-9]+$")
    connector_id: str = Field(min_length=3, max_length=128, pattern=r"^[a-z][a-z0-9_.-]+$")
    connector_version: str = Field(min_length=1, max_length=32)
    provider: ConnectorProvider
    protocol: ConnectorProtocol
    transport: ConnectorTransport
    organization_id: UUID
    enabled: bool = False
    scope: ConnectorScope
    endpoint_url: str | None = Field(default=None, max_length=2048)
    allowed_hosts: set[str] = Field(default_factory=set, max_length=50)
    http_method: str | None = None
    mcp_server_name: str | None = Field(default=None, min_length=1, max_length=128)
    mcp_tool_name: str | None = Field(default=None, min_length=1, max_length=128)
    n8n_workflow_id: str | None = Field(default=None, min_length=1, max_length=128)
    secret_ref: str = Field(
        min_length=12,
        max_length=256,
        pattern=r"^secret://[a-zA-Z0-9_./:-]+$",
    )
    granted_scopes: set[str] = Field(default_factory=set, max_length=100)
    timeout_seconds: int = Field(default=20, ge=1, le=120)
    approval_required: bool = True

    @field_validator("allowed_hosts")
    @classmethod
    def normalize_hosts(cls, value: set[str]) -> set[str]:
        normalized: set[str] = set()
        for host in value:
            item = host.strip().lower().rstrip(".")
            if (
                not item
                or "://" in item
                or "/" in item
                or ":" in item
                or "@" in item
                or item == "localhost"
                or item.endswith((".localhost", ".local", ".internal", ".test"))
            ):
                raise ValueError("allowed_hosts must contain public DNS hostnames only")
            try:
                ipaddress.ip_address(item)
            except ValueError:
                pass
            else:
                raise ValueError("IP literals are not allowed in connector host allowlists")
            if "." not in item:
                raise ValueError("allowed_hosts must contain fully qualified hostnames")
            normalized.add(item)
        return normalized

    @field_validator("http_method")
    @classmethod
    def normalize_http_method(cls, value: str | None) -> str | None:
        if value is None:
            return None
        method = value.upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("Unsupported connector HTTP method")
        return method

    @model_validator(mode="after")
    def validate_protocol_contract(self) -> ConnectorManifest:
        parsed = None
        if self.endpoint_url is not None:
            parsed = urlsplit(self.endpoint_url)
            try:
                port = parsed.port
            except ValueError as exc:
                raise ValueError("Connector endpoint port is invalid") from exc
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or port not in {None, 443}
            ):
                raise ValueError("Connector endpoint must be a clean HTTPS URL on port 443")
            host = parsed.hostname.lower().rstrip(".")
            if host not in self.allowed_hosts:
                raise ValueError("Connector endpoint host must be explicitly allowlisted")

        if self.protocol == ConnectorProtocol.API:
            if self.transport != ConnectorTransport.HTTPS:
                raise ValueError("API connectors must use HTTPS transport")
            if parsed is None or self.http_method is None or not self.allowed_hosts:
                raise ValueError("API connectors require endpoint, allowlist, and HTTP method")
            if any((self.mcp_server_name, self.mcp_tool_name, self.n8n_workflow_id)):
                raise ValueError("API connector cannot define MCP or n8n targets")
        elif self.protocol == ConnectorProtocol.MCP:
            if self.transport != ConnectorTransport.MCP_STREAMABLE_HTTP:
                raise ValueError("MCP connectors must use streamable HTTP transport")
            if parsed is None or not self.allowed_hosts or not self.mcp_server_name or not self.mcp_tool_name:
                raise ValueError("MCP connectors require endpoint, allowlist, server and tool names")
            if any((self.http_method, self.n8n_workflow_id)):
                raise ValueError("MCP connector cannot define API or n8n targets")
        elif self.protocol == ConnectorProtocol.N8N:
            if self.transport != ConnectorTransport.N8N_WEBHOOK:
                raise ValueError("n8n connectors must use n8n webhook transport")
            if not self.n8n_workflow_id:
                raise ValueError("n8n connectors require an explicit workflow ID")
            if any((self.endpoint_url, self.http_method, self.mcp_server_name, self.mcp_tool_name)):
                raise ValueError("n8n connector cannot define API or MCP targets")
            if self.allowed_hosts:
                raise ValueError("n8n endpoint authority remains in the existing server configuration")

        if self.provider == ConnectorProvider.CUSTOM and self.enabled:
            raise ValueError("Custom connectors remain disabled until separately reviewed")
        return self
