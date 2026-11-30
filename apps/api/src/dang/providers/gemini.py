from __future__ import annotations

import asyncio
import re

import httpx

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
    ProviderRejectedError,
    ProviderResponseInvalidError,
    ProviderUnavailableError,
)
from dang.providers.http_base import _HTTPProvider, validate_provider_base_url


class GeminiProvider(_HTTPProvider):
    """Google Gemini generateContent adapter."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        capabilities: ProviderCapabilities,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 60.0,
        client=None,
        allow_preview_models: bool = False,
    ) -> None:
        if not api_key.strip():
            raise ValueError("Gemini API key is required")
        if not re.fullmatch(r"gemini-[A-Za-z0-9][A-Za-z0-9._-]{0,127}", model):
            raise ValueError("A valid Gemini model ID is required")
        if (
            not capabilities.provider_id.startswith("gemini")
            or capabilities.model_id != model
        ):
            raise ValueError("Gemini capability identity does not match adapter configuration")
        super().__init__(capabilities=capabilities, timeout_seconds=timeout_seconds, client=client)
        self._url = (
            validate_provider_base_url(base_url, allow_loopback_http=False)
            + f"/models/{model}:generateContent"
        )
        self._api_key = api_key
        self._allow_preview_models = allow_preview_models
        self._model_url = (
            validate_provider_base_url(base_url, allow_loopback_http=False)
            + f"/models/{model}"
        )
        self._model_verified = False
        self._model_verification_lock = asyncio.Lock()

    async def _verify_model_support(self) -> None:
        if self._model_verified:
            return
        async with self._model_verification_lock:
            if self._model_verified:
                return
            try:
                if self._client is not None:
                    response = await self._client.get(
                        self._model_url,
                        headers={"x-goog-api-key": self._api_key},
                        timeout=self._timeout,
                    )
                else:
                    async with httpx.AsyncClient(timeout=self._timeout) as client:
                        response = await client.get(
                            self._model_url,
                            headers={"x-goog-api-key": self._api_key},
                        )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise ProviderUnavailableError(
                    "Gemini model availability check is temporarily unavailable"
                ) from exc
            if response.status_code == 429 or response.status_code >= 500:
                raise ProviderUnavailableError(
                    "Gemini model availability check is temporarily unavailable"
                )
            if response.is_error:
                raise ProviderRejectedError(
                    "Gemini model is not available to this API key"
                )
            try:
                metadata = response.json()
                if not isinstance(metadata, dict):
                    raise ValueError
                lifecycle = str(
                    metadata.get("lifecycleStatus")
                    or metadata.get("launchStage")
                    or ""
                ).lower()
                descriptive_text = " ".join(
                    str(metadata.get(field, ""))
                    for field in ("name", "displayName", "description")
                ).lower()
                retired_markers = ("retired", "deprecated", "end_of_life", "discontinued")
                preview_markers = ("preview", "experimental", "-exp", "_exp")
                if any(
                    marker in lifecycle or marker in descriptive_text
                    for marker in retired_markers
                ):
                    raise ProviderRejectedError(
                        "Gemini model is retired or deprecated"
                    )
                if (
                    not self._allow_preview_models
                    and any(
                        marker in lifecycle or marker in descriptive_text
                        for marker in preview_markers
                    )
                ):
                    raise ProviderRejectedError(
                        "Gemini preview or experimental model is disabled"
                    )
                methods = metadata.get("supportedGenerationMethods")
                if not isinstance(methods, list) or "generateContent" not in methods:
                    raise ValueError
            except (ValueError, AttributeError, TypeError) as exc:
                raise ProviderRejectedError(
                    "Gemini model does not advertise generateContent support"
                ) from exc
            self._model_verified = True

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        await self._verify_model_support()
        system_parts = [item.content for item in request.messages if item.role == "system"]
        contents = [
            {
                "role": "model" if item.role == "assistant" else "user",
                "parts": [{"text": item.content}],
            }
            for item in request.messages
            if item.role != "system"
        ]
        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_output_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {
                "parts": [{"text": "\n\n".join(system_parts)}]
            }
        if request.response_schema is not None:
            payload["generationConfig"]["responseMimeType"] = "application/json"
            payload["generationConfig"]["responseJsonSchema"] = dict(request.response_schema)
        body = await self._post(
            self._url,
            headers={"Content-Type": "application/json", "x-goog-api-key": self._api_key},
            payload=payload,
        )
        try:
            candidate = body["candidates"][0]
            content = "".join(
                part["text"] for part in candidate["content"]["parts"]
                if isinstance(part.get("text"), str)
            )
            if not content.strip():
                raise ValueError
            usage = body.get("usageMetadata")
            return GenerationResponse(
                content=content,
                provider_id=self.capabilities.provider_id,
                model_id=self.capabilities.model_id,
                input_tokens=self._usage(usage, "promptTokenCount"),
                output_tokens=self._usage(usage, "candidatesTokenCount"),
                finish_reason=candidate.get("finishReason"),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderResponseInvalidError(
                "Gemini response did not match the expected contract"
            ) from exc
