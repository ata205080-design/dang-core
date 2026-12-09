"""Opt-in, non-confidential free-tier text. Never used by RAG, voice, or tools."""
from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID

from dang.providers.contracts import ChatMessage, GenerationRequest, LLMProvider, ProviderCapabilities
from dang.providers.gemini import GeminiProvider

FREE_CHAT_MODEL = "gemini-3.5-flash-lite"
FREE_CHAT_TASK = "public_free_chat"
FREE_CHAT_POLICY = "public-text-only-v1"


@dataclass(frozen=True, slots=True)
class GeminiFreeChat:
    provider: LLMProvider
    organizations: frozenset[UUID]

    async def answer(self, *, text: str, language: str) -> str:
        if self.provider.capabilities.model_id != FREE_CHAT_MODEL:
            raise RuntimeError("Free chat provider is misconfigured")
        result = await self.provider.generate(GenerationRequest(
            messages=(
                ChatMessage("system", "Respond helpfully and briefly in the requested language. "
                            f"Requested language: {language}."),
                ChatMessage("user", text),
            ),
            task=FREE_CHAT_TASK, language=language, data_classification="public",
            max_output_tokens=512,
        ))
        if result.model_id != FREE_CHAT_MODEL:
            raise RuntimeError("Unexpected free chat model")
        return result.content


def configured_gemini_free_chat() -> GeminiFreeChat | None:
    enabled = os.getenv("DANG_FREE_CHAT_ENABLED", "false").strip().lower()
    if enabled not in {"true", "false"}:
        raise RuntimeError("DANG_FREE_CHAT_ENABLED must be true or false")
    if enabled == "false":
        return None
    if os.getenv("DANG_FREE_CHAT_VERIFIED_FREE_PROJECT", "").strip().lower() != "true":
        raise RuntimeError("Use a verified Free Gemini project (billing disabled)")
    key = os.getenv("DANG_FREE_CHAT_GEMINI_API_KEY", "").strip()
    other_keys = {os.getenv(name, "").strip() for name in (
        "DANG_LLM_GEMINI_API_KEY", "DANG_LLM_GEMINI_SECURITY_API_KEY",
        "DANG_GEMINI_LIVE_PILOT_API_KEY",
    )}
    if not key or key in other_keys:
        raise RuntimeError("Free chat requires a separate server-side Gemini key")
    try:
        orgs = frozenset(UUID(value.strip()) for value in
                         os.getenv("DANG_FREE_CHAT_ORG_ALLOWLIST", "").split(",") if value.strip())
    except ValueError as exc:
        raise RuntimeError("Free chat requires a valid organization allowlist") from exc
    if not orgs:
        raise RuntimeError("Free chat requires an explicit organization allowlist")
    provider = GeminiProvider(
        model=FREE_CHAT_MODEL,
        api_key=key,
        provider_id="gemini-free-chat",
        capabilities=ProviderCapabilities(
            provider_id="gemini-free-chat", model_id=FREE_CHAT_MODEL, local=False,
            supported_tasks=frozenset({FREE_CHAT_TASK}), max_output_tokens=512,
        ), timeout_seconds=18,
    )
    return GeminiFreeChat(provider, orgs)
