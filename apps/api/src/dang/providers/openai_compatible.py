from __future__ import annotations

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
    ProviderResponseInvalidError,
)
from dang.providers.http_base import _HTTPProvider


class OpenAICompatibleProvider(_HTTPProvider):
    """Adapter for OpenAI-compatible /chat/completions endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        provider_id: str,
        api_key: str | None,
        capabilities: ProviderCapabilities,
        timeout_seconds: float = 60.0,
        client=None,
    ) -> None:
        if not base_url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("Provider URL must use HTTPS except for loopback development endpoints")
        if capabilities.provider_id != provider_id or capabilities.model_id != model:
            raise ValueError("Provider capability identity does not match adapter configuration")
        super().__init__(capabilities=capabilities, timeout_seconds=timeout_seconds, client=client)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload = {
            "model": self.capabilities.model_id,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in request.messages
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens,
        }
        if request.response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "dang_response",
                    "strict": True,
                    "schema": dict(request.response_schema),
                },
            }
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        body = await self._post(self._url, headers=headers, payload=payload)
        try:
            content = body["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError
            usage = body.get("usage")
            return GenerationResponse(
                content=content,
                provider_id=self.capabilities.provider_id,
                model_id=self.capabilities.model_id,
                input_tokens=self._usage(usage, "prompt_tokens"),
                output_tokens=self._usage(usage, "completion_tokens"),
                finish_reason=body["choices"][0].get("finish_reason"),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderResponseInvalidError(
                "OpenAI-compatible provider response did not match the expected contract"
            ) from exc
