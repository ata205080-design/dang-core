# Conversation memory

Conversation memory is distinct from the organization's RAG knowledge base.

- RAG contains reusable organization documents and policies.
- Conversation history contains messages from one user-owned conversation.
- Conversation memory is a compact, versioned summary of that same conversation.

All conversation operations use the verified user's Supabase access token, not a service-role bearer. SQL RPCs verify active organization membership and conversation ownership. Conversation creation is idempotent by organization, user and client request ID; reusing the request ID with a different title is rejected. Message append is idempotent by conversation, request ID and role; reusing an append key with different content is rejected.

Memory updates use compare-and-swap on the expected version; a stale summarizer cannot overwrite a newer summary. The context RPC returns the last message covered by the summary, so unchanged history is not repeatedly summarized.

The service loads bounded recent history and summary. Common credential forms are redacted before historical text enters model prompts and before summaries are persisted. The summarizer treats historical messages as untrusted data and uses the model router's data-classification policy. Conversation history is passed separately from RAG context into Planner and final response generation.

The database migrations are additive. They do not modify existing conversation/message rows and cascade memory/receipt deletion when the parent conversation or user is deleted. Validate the migrations on a disposable database before any production application. Clients should send a stable \`request_id\` and reuse it for network retries.
