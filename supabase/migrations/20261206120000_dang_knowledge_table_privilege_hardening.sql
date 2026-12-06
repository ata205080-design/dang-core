begin;

-- RLS does not constrain TRUNCATE, and application users have no need to
-- create triggers or foreign keys on knowledge tables. Remove these
-- non-row-scoped capabilities even if an earlier baseline granted ALL.
revoke truncate, references, trigger
    on table public.knowledge_documents, public.knowledge_chunks
    from public, anon, authenticated;

commit;
