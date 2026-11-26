begin;

create or replace function private.normalize_knowledge_search_text(p_text text)
returns text
language sql
immutable
parallel safe
set search_path = pg_catalog
as $function$
    select btrim(
        regexp_replace(
            replace(
                translate(
                    lower(coalesce(p_text, '')),
                    'كيىأإآ',
                    'کییااا'
                ),
                chr(8204),
                ' '
            ),
            '[ًٌٍَُِّْـٰٕٓٔ]',
            '',
            'g'
        )
    );
$function$;

revoke all on function private.normalize_knowledge_search_text(text) from public, anon;
grant execute on function private.normalize_knowledge_search_text(text) to authenticated, service_role;

create index if not exists knowledge_chunks_content_normalized_fts_idx
    on public.knowledge_chunks
    using gin (
        to_tsvector('simple', private.normalize_knowledge_search_text(content))
    );

create or replace function public.search_knowledge_chunks_lexical(
    p_organization_id uuid,
    p_query text,
    p_match_count integer default 8,
    p_document_id uuid default null
)
returns table(chunk_id uuid, document_id uuid, content text, metadata jsonb, similarity real)
language sql
stable
security invoker
set search_path = pg_catalog, public, private
as $function$
    with query_input as (
        select websearch_to_tsquery(
            'simple',
            private.normalize_knowledge_search_text(p_query)
        ) as tsq
    )
    select kc.id, kc.document_id, kc.content, kc.metadata,
           ts_rank_cd(
               to_tsvector('simple', private.normalize_knowledge_search_text(kc.content)),
               query_input.tsq
           )::real
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
      cross join query_input
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and (p_document_id is null or kd.id = p_document_id)
       and to_tsvector(
           'simple',
           private.normalize_knowledge_search_text(kc.content)
       ) @@ query_input.tsq
       and private.is_org_member(p_organization_id)
     order by 5 desc, kc.id
     limit greatest(1, least(coalesce(p_match_count, 8), 200));
$function$;

revoke all on function public.search_knowledge_chunks_lexical(uuid, text, integer, uuid) from public, anon;
grant execute on function public.search_knowledge_chunks_lexical(uuid, text, integer, uuid) to authenticated;

commit;
