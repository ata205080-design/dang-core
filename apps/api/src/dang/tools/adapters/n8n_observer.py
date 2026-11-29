from __future__ import annotations

from typing import Any, ClassVar
from urllib.parse import quote, urlsplit

import httpx

from dang.tools.recovery import ExternalExecutionState


class N8nExecutionObserver:
    """Read-only observer for n8n execution metadata and persisted node output."""

    _SUPPORTED_STATUSES: ClassVar[frozenset[str]] = frozenset(
        {
            "new",
            "running",
            "waiting",
            "success",
            "error",
            "crashed",
            "canceled",
            "unknown",
        }
    )

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        normalized_url = base_url.rstrip("/")
        parsed_url = urlsplit(normalized_url)
        if parsed_url.scheme.lower() != "https" or not parsed_url.hostname:
            raise ValueError("n8n API base URL must use HTTPS and include a hostname")
        if (
            parsed_url.username is not None
            or parsed_url.password is not None
            or "?" in normalized_url
            or "#" in normalized_url
            or any(character.isspace() for character in normalized_url)
        ):
            raise ValueError("n8n API base URL must not contain credentials, query, fragment, or whitespace")
        try:
            parsed_url.port
        except ValueError as exc:
            raise ValueError("n8n API base URL has an invalid port") from exc
        if not api_key.strip() or "\r" in api_key or "\n" in api_key:
            raise ValueError("n8n API key is required and must be a single-line value")
        if not 1 <= timeout_seconds <= 60:
            raise ValueError("Timeout must be between 1 and 60 seconds")
        self._base_url = normalized_url
        self._api_key = api_key
        self._timeout = httpx.Timeout(
            timeout_seconds,
            connect=min(timeout_seconds, 5.0),
        )
        self._transport = transport

    async def get_execution_state(
        self, *, workflow_id: str, execution_id: str
    ) -> ExternalExecutionState:
        if not workflow_id.strip() or not execution_id.strip():
            raise ValueError("Workflow ID and execution ID are required")

        encoded_execution_id = quote(execution_id, safe="")
        url = f"{self._base_url}/api/v1/executions/{encoded_execution_id}"
        headers = {"X-N8N-API-KEY": self._api_key, "Accept": "application/json"}

        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.get(
                url,
                params={"includeData": "true"},
                headers=headers,
            )
            response.raise_for_status()
            payload: Any = response.json()

        if not isinstance(payload, dict):
            raise TypeError("n8n execution response must be an object")

        returned_execution_id = payload.get("id")
        if str(returned_execution_id or "") != execution_id:
            raise ValueError("n8n response belongs to a different execution")
        returned_workflow_id = payload.get("workflowId")
        if returned_workflow_id != workflow_id:
            raise ValueError("n8n execution belongs to a different workflow")

        status = payload.get("status")
        if status not in self._SUPPORTED_STATUSES:
            status = "unknown"

        execution_data = payload.get("data")
        result_data = (
            execution_data.get("resultData")
            if isinstance(execution_data, dict)
            else None
        )
        run_data = (
            result_data.get("runData")
            if isinstance(result_data, dict)
            else None
        )
        result_available = (
            isinstance(run_data, dict)
            and any(
                isinstance(node_runs, list)
                and any(
                    isinstance(node_run, dict)
                    and isinstance(node_run.get("data"), dict)
                    and bool(node_run["data"])
                    for node_run in node_runs
                )
                for node_runs in run_data.values()
            )
        )
        evidence_reference = (
            f"n8n://{workflow_id}/executions/{execution_id}"
            if status == "success" and result_available
            else None
        )

        return ExternalExecutionState(
            status=status,
            result_available=result_available,
            evidence_reference=evidence_reference,
        )
