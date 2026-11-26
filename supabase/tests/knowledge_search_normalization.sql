do $test$
declare
    normalized text;
    searchable tsvector;
    query_terms tsquery;
    organization_id uuid := '11111111-1111-4111-8111-111111111111';
    persian_document_id uuid := '22222222-2222-4222-8222-222222222222';
    arabic_document_id uuid := '33333333-3333-4333-8333-333333333333';
    found_chunk_id uuid;
begin
    normalized := private.normalize_knowledge_search_text(
        'كِتاب يَومى می‌رود إدارة'
    );

    if normalized <> 'کتاب یومی می رود اداره' then
        raise exception 'Persian/Arabic normalization mismatch: %', normalized;
    end if;

    searchable := to_tsvector(
        'simple',
        private.normalize_knowledge_search_text('سیاست مرخصی کارمندان')
    );
    query_terms := websearch_to_tsquery(
        'simple',
        private.normalize_knowledge_search_text('سیاستِ مرخصی')
    );

    if not searchable @@ query_terms then
        raise exception 'Persian normalized lexical query did not match expected text';
    end if;

    searchable := to_tsvector(
        'simple',
        private.normalize_knowledge_search_text('إدارة الموارد البشرية')
    );
    query_terms := websearch_to_tsquery(
        'simple',
        private.normalize_knowledge_search_text('ادارة الموارد البشرية')
    );

    if not searchable @@ query_terms then
        raise exception 'Arabic normalized lexical query did not match expected text';
    end if;

    insert into public.knowledge_documents (id, organization_id, status)
    values
        (persian_document_id, organization_id, 'ready'),
        (arabic_document_id, organization_id, 'ready');

    insert into public.knowledge_chunks (
        organization_id, document_id, content, metadata
    )
    values
        (organization_id, persian_document_id, 'سیاست مرخصی کارمندان', '{}'::jsonb),
        (organization_id, arabic_document_id, 'إدارة الموارد البشرية', '{}'::jsonb);

    select result.chunk_id
      into found_chunk_id
      from public.search_knowledge_chunks_lexical(
          organization_id,
          'سیاستِ مرخصی',
          10,
          persian_document_id
      ) as result
     limit 1;

    if found_chunk_id is null then
        raise exception 'Persian lexical RPC failed to retrieve normalized content';
    end if;

    found_chunk_id := null;
    select result.chunk_id
      into found_chunk_id
      from public.search_knowledge_chunks_lexical(
          organization_id,
          'ادارة الموارد البشرية',
          10,
          arabic_document_id
      ) as result
     limit 1;

    if found_chunk_id is null then
        raise exception 'Arabic lexical RPC failed to retrieve normalized content';
    end if;

    if not exists (
        select 1
          from pg_indexes
         where schemaname = 'public'
           and indexname = 'knowledge_chunks_content_normalized_fts_idx'
    ) then
        raise exception 'Normalized lexical GIN index was not created';
    end if;
end;
$test$;
