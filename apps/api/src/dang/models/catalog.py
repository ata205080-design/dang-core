from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import httpx

from dang.audio.contracts import GoogleAccessTokenSource
from dang.audio.google import GoogleADCAuthTokenSource
from dang.models.execution import model_supports_text_generation


_GEMINI_NAME = re.compile(r"(?:^|/)gemini[-/]", re.IGNORECASE)
_PREVIEW_MARKERS = ("preview", "experimental", "-exp", "_exp")


def _as_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _lifecycle(model: Mapping[str, Any]) -> str:
    explicit = model.get("launchStage") or model.get("lifecycleStatus")
    if isinstance(explicit, str) and explicit.strip():
        normalized = explicit.strip().lower()
        return {
            "ga": "ga",
            "public_preview": "public_preview",
            "private_preview": "private_preview",
            "experimental": "experimental",
        }.get(normalized, normalized)
    identity = " ".join(
        str(model.get(key, "")) for key in ("name", "displayName", "description")
    ).lower()
    if any(marker in identity for marker in _PREVIEW_MARKERS):
        return "preview"
    return "unspecified"


def _developer_model(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    name = raw.get("name")
    if not isinstance(name, str) or not _GEMINI_NAME.search(name):
        return None
    methods = _as_string_list(raw.get("supportedGenerationMethods"))
    capabilities = []
    if "generateContent" in methods:
        capabilities.append("generate_content")
    if model_supports_text_generation(raw):
        capabilities.append("text_generation")
    if "countTokens" in methods:
        capabilities.append("count_tokens")
    if "embedContent" in methods or "batchEmbedContents" in methods:
        capabilities.append("embeddings")
    return {
        "id": name.removeprefix("models/"),
        "display_name": raw.get("displayName") if isinstance(raw.get("displayName"), str) else name,
        "description": raw.get("description") if isinstance(raw.get("description"), str) else None,
        "surface": "gemini_developer_api",
        "lifecycle_status": _lifecycle(raw),
        "availability": "catalog_listed_not_execution_verified",
        "execution_eligible": False,
        "capabilities": capabilities,
        "supported_methods": methods,
        "input_token_limit": raw.get("inputTokenLimit"),
        "output_token_limit": raw.get("outputTokenLimit"),
        "modalities": {
            "input": _as_string_list(raw.get("supportedInputTypes")),
            "output": _as_string_list(raw.get("supportedOutputTypes")),
            "metadata_complete": (
                isinstance(raw.get("supportedInputTypes"), list)
                or isinstance(raw.get("supportedOutputTypes"), list)
            ),
        },
    }


def _agent_platform_catalog_host(region: str) -> str:
    if region == "global":
        return "https://aiplatform.googleapis.com"
    if region in {"us", "eu"}:
        return f"https://aiplatform.{region}.rep.googleapis.com"
    return f"https://{region}-aiplatform.googleapis.com"


def _agent_platform_model(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    name = raw.get("name")
    if not isinstance(name, str) or not _GEMINI_NAME.search(name):
        return None
    actions = raw.get("supportedActions")
    action_names = sorted(actions.keys()) if isinstance(actions, dict) else []
    model_id = name.rsplit("/", 1)[-1]
    return {
        "id": model_id,
        "resource_name": name,
        "display_name": raw.get("displayName") if isinstance(raw.get("displayName"), str) else name,
        "description": raw.get("description") if isinstance(raw.get("description"), str) else None,
        "surface": "agent_platform_model_garden",
        "lifecycle_status": _lifecycle(raw),
        "availability": "model_garden_listed_not_inference_verified",
        "execution_eligible": False,
        "capabilities": ["model_garden_deployable"] if "deploy" in action_names else [],
        "supported_methods": action_names,
        "version_id": raw.get("versionId") if isinstance(raw.get("versionId"), str) else None,
        "modalities": {"input": [], "output": [], "metadata_complete": False},
    }


class GoogleModelCatalogService:
    """Discover Google Gemini models from the APIs visible to this project.

    Catalog presence is not proof of runtime entitlement. Deprecated resources can
    remain visible in some Google model lists, so lifecycle is never guessed as GA.
    """

    def __init__(
        self,
        *,
        api_key: str = "",
        project_id: str = "",
        region: str = "us-central1",
        client: httpx.AsyncClient | None = None,
        token_source: GoogleAccessTokenSource | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.project_id = project_id.strip()
        self.region = region.strip()
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,62}", self.region):
            raise ValueError("A valid Agent Platform catalog location is required")
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False)
        self._owns_client = client is None
        self._token_source = token_source or GoogleADCAuthTokenSource()
        self._pagination_truncated_sources: set[str] = set()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_developer_api_models(self) -> list[dict[str, Any]]:
        if not self.api_key:
            return []
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        page_token: str | None = None
        output: list[dict[str, Any]] = []
        for _ in range(20):
            params: dict[str, str | int] = {"pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            response = await self._client.get(
                url,
                params=params,
                headers={"x-goog-api-key": self.api_key},
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError("Gemini Developer API returned an invalid catalog response")
            models = body.get("models", [])
            if isinstance(models, list):
                output.extend(
                    normalized
                    for item in models
                    if isinstance(item, dict)
                    if (normalized := _developer_model(item)) is not None
                )
            page_token = body.get("nextPageToken")
            if not isinstance(page_token, str) or not page_token:
                break
        if page_token:
            self._pagination_truncated_sources.add("gemini_developer_api")
        return output

    async def list_agent_platform_models(self) -> list[dict[str, Any]]:
        if not self.project_id:
            return []
        token = await self._token_source.get_access_token()
        host = _agent_platform_catalog_host(self.region)
        # Publisher model listing is currently exposed by the v1beta1 Model Garden API.
        url = f"{host}/v1beta1/publishers/google/models"
        page_token: str | None = None
        output: list[dict[str, Any]] = []
        for _ in range(20):
            params: dict[str, str | int] = {
                "listAllVersions": "true",
                "pageSize": 100,
            }
            if page_token:
                params["pageToken"] = page_token
            response = await self._client.get(
                url,
                params=params,
                headers={
                    "Authorization": f"Bearer {token}",
                    "x-goog-user-project": self.project_id,
                },
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError("Agent Platform returned an invalid model catalog response")
            models = body.get("publisherModels", [])
            if isinstance(models, list):
                output.extend(
                    normalized
                    for item in models
                    if isinstance(item, dict)
                    if (normalized := _agent_platform_model(item)) is not None
                )
            page_token = body.get("nextPageToken")
            if not isinstance(page_token, str) or not page_token:
                break
        if page_token:
            self._pagination_truncated_sources.add("agent_platform_model_garden")
        return output

    async def list_catalog(self) -> dict[str, Any]:
        sources: dict[str, str] = {}
        models: list[dict[str, Any]] = []
        if self.api_key:
            models.extend(await self.list_developer_api_models())
            sources["gemini_developer_api"] = "available"
        else:
            sources["gemini_developer_api"] = "not_configured"
        if self.project_id:
            models.extend(await self.list_agent_platform_models())
            sources["agent_platform_model_garden"] = "available"
        else:
            sources["agent_platform_model_garden"] = "not_configured"

        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for model in models:
            unique[(model["surface"], model["id"])] = model
        return {
            "provider": "google",
            "models": sorted(unique.values(), key=lambda item: (item["surface"], item["id"])),
            "sources": sources,
            "pagination_truncated_sources": sorted(self._pagination_truncated_sources),
            "execution_verification": "not_performed",
            "lifecycle_note": (
                "Google catalog APIs do not reliably expose retirement status for every model. "
                "Unspecified status must not be interpreted as guaranteed GA or executable."
            ),
        }
