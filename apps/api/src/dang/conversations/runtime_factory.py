from __future__ import annotations

from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import SupabaseConversationStore
from dang.conversations.summarizer import LLMConversationSummarizer
from dang.core.runtime_factory import build_model_router_from_environment
from dang.integrations.supabase_rest import SupabaseRestClient


def build_conversation_memory_service(
    *,
    supabase_client: SupabaseRestClient,
) -> ConversationMemoryService:
    model_router, routing_policy = build_model_router_from_environment()
    return ConversationMemoryService(
        store=SupabaseConversationStore(supabase_client),
        summarizer=LLMConversationSummarizer(
            model_router=model_router,
            routing_policy=routing_policy,
        ),
        history_limit=40,
        summarize_after_messages=24,
        max_summary_chars=16000,
    )
