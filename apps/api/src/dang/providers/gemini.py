from __future__ import annotations

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
    ProviderResponseInvalidError,
    ProviderUsageReceipt,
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
    ) -> None:
        if not api_key.strip():
            raise ValueError("Gemini API key is required")
        if capabilities.provider_id != "gemini" or capabilities.model_id != model:
            raise ValueError("Gemini capability identity does not match adapter configuration")
        super().__init__(capabilities=capabilities, timeout_seconds=timeout_seconds, client=client)
        self._url = (
            validate_provider_base_url(base_url, allow_loopback_http=False)
            + f"/models/{model}:generateContent"
        )
        self._api_key = api_key

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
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
            usage_receipt = self._usage_receipt(body)
            return GenerationResponse(
                content=content,
                provider_id=self.capabilities.provider_id,
                model_id=self.capabilities.model_id,
                input_tokens=usage_receipt.prompt_token_count,
                output_tokens=usage_receipt.candidates_token_count,
                finish_reason=candidate.get("finishReason"),
                usage_receipt=usage_receipt,
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderResponseInvalidError(
                "Gemini response did not match the expected contract"
            ) from exc

    @staticmethod
    def _usage_receipt(body: dict) -> ProviderUsageReceipt:
        response_id = body.get("responseId")
        model_version = body.get("modelVersion")
        response_id = response_id if isinstance(response_id, str) and response_id else None
        model_version = model_version if isinstance(model_version, str) and model_version else None
        metadata = body.get("usageMetadata")
        if metadata is None:
            return ProviderUsageReceipt(
                status="missing",
                provider_response_id=response_id,
                provider_model_version=model_version,
            )
        if not isinstance(metadata, dict):
            return ProviderUsageReceipt(
                status="invalid",
                provider_response_id=response_id,
                provider_model_version=model_version,
            )

        fields = {
            "prompt_token_count": "promptTokenCount",
            "candidates_token_count": "candidatesTokenCount",
            "total_token_count": "totalTokenCount",
            "cached_content_token_count": "cachedContentTokenCount",
            "thoughts_token_count": "thoughtsTokenCount",
            "tool_use_prompt_token_count": "toolUsePromptTokenCount",
        }
        counts: dict[str, int | None] = {}
        invalid = False
        for attribute, source_key in fields.items():
            raw = metadata.get(source_key)
            if raw is None:
                counts[attribute] = None
            elif type(raw) is int and raw >= 0:
                counts[attribute] = raw
            else:
                counts[attribute] = None
                invalid = True

        required = (
            counts["prompt_token_count"],
            counts["candidates_token_count"],
            counts["total_token_count"],
        )
        status = "invalid" if invalid else (
            "verified" if all(value is not None for value in required) else "incomplete"
        )
        if status == "verified":
            known_components = (
                counts["prompt_token_count"]
                + counts["candidates_token_count"]
                + (counts["tool_use_prompt_token_count"] or 0)
                + (counts["thoughts_token_count"] or 0)
            )
            if counts["total_token_count"] < known_components:
                status = "invalid"

        traffic_type = metadata.get("trafficType")
        if not isinstance(traffic_type, str) or not traffic_type:
            traffic_type = None
        return ProviderUsageReceipt(
            status=status,
            provider_response_id=response_id,
            provider_model_version=model_version,
            traffic_type=traffic_type,
            **counts,
        )
