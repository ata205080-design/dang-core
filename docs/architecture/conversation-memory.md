# Conversation memory

Conversation memory is distinct from the organization's RAG knowledge base.

- RAG contains reusable organization documents and policies.
- Conversation history contains messages from one user-owned conversation.
- Conversation memory is a compact, versioned summary of that same conversation.

All conversation operations use the verified user's Supabase access token, not a service-role bearer. SQL RPCs verify the active organization membership and conversation owner. Message append is idempotent by conversation, request ID and role. Memory updates use compare-and-swap on the expected version; a stale summarizer cannot overwrite a newer summary.

The service loads a bounded recent history and summary. The summarizer treats all historical messages as untrusted data, excludes credentials and secrets, and uses the model router's data-classification policy. Conversation history is passed separately from RAG context into Planner and final response generation.

The database migration is additive. It does not modify existing conversation/message rows and cascades memory/receipt deletion when the parent conversation or user is deleted. It must be validated on a disposable database before any production application.
