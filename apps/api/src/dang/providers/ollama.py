from __future__ import annotations

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
    ProviderResponseInvalidError,
)
from dang.providers.http_base import _HTTPProvider


class OllamaProvider(_HTTPProvider):
    """Local Ollama /api/chat adapter."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        capabilities: ProviderCapabilities,
        timeout_seconds: float = 120.0,
        client=None,
    ) -> None:
        if not base_url.startswith(("http://127.0.0.1", "http://localhost", "https://")):
            raise ValueError("Ollama URL must be HTTPS or a loopback development endpoint")
        if not capabilities.local or capabilities.provider_id != "ollama":
            raise ValueError("Ollama must be registered as a local provider")
        if capabilities.model_id != model:
            raise ValueError("Ollama capability identity does not match adapter configuration")
        super().__init__(capabilities=capabilities, timeout_seconds=timeout_seconds, client=client)
        self._url = base_url.rstrip("/") + "/api/chat"

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        payload = {
            "model": self.capabilities.model_id,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in request.messages
            ],
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_output_tokens,
            },
        }
        if request.response_schema is not None:
            payload["format"] = dict(request.response_schema)
        body = await self._post(
            self._url,
            headers={"Content-Type": "application/json"},
            payload=payload,
        )
        try:
            content = body["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError
            return GenerationResponse(
                content=content,
                provider_id=self.capabilities.provider_id,
                model_id=self.capabilities.model_id,
                input_tokens=self._usage(body, "prompt_eval_count"),
                output_tokens=self._usage(body, "eval_count"),
                finish_reason="stop" if body.get("done") is True else None,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderResponseInvalidError(
                "Ollama response did not match the expected contract"
            ) from exc
