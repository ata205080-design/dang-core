begin;

create or replace function public.normalize_knowledge_search_text(p_value text)
returns text
language sql
immutable
parallel safe
set search_path = pg_catalog
as $function$
    select btrim(
        regexp_replace(
            translate(
                lower(coalesce(p_value, '')),
                'كيىأإآةـًٌٍَُِّْٰۖۗۘۙۚۛۜ۝۞ۣ۟۠ۡۢۤۥۦۧۨ۩۪ۭ۫۬',
                'کییاااه'
            ),
            '[[:space:]]+',
            ' ',
            'g'
        )
    );
$function$;

comment on function public.normalize_knowledge_search_text(text) is
    'Normalizes common Arabic/Persian letter variants and diacritics for lexical retrieval; not transliteration.';

create index if not exists knowledge_chunks_lexical_search_idx
    on public.knowledge_chunks
    using gin (to_tsvector('simple', public.normalize_knowledge_search_text(content)));

create or replace function public.search_knowledge_chunks_lexical(
    p_organization_id uuid,
    p_query text,
    p_match_count integer default 8,
    p_document_id uuid default null
)
returns table (
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity double precision
)
language sql
stable
security invoker
set search_path = pg_catalog, public, private
as $function$
    with normalized_query as (
        select public.normalize_knowledge_search_text(p_query) as value
    ),
    query_terms as (
        select plainto_tsquery('simple', value) as value
          from normalized_query
         where value <> ''
    )
    select
        chunk.id as chunk_id,
        chunk.document_id,
        chunk.content,
        chunk.metadata,
        ts_rank_cd(
            to_tsvector(
                'simple',
                public.normalize_knowledge_search_text(chunk.content)
            ),
            query_terms.value
        )::double precision as similarity
      from public.knowledge_chunks chunk
      join public.knowledge_documents document
        on document.id = chunk.document_id
       and document.organization_id = chunk.organization_id
      cross join query_terms
     where p_organization_id is not null
       and p_query is not null
       and char_length(p_query) between 1 and 4000
       and coalesce(p_match_count, 8) between 1 and 100
       and chunk.organization_id = p_organization_id
       and document.organization_id = p_organization_id
       and document.status = 'ready'
       and (p_document_id is null or chunk.document_id = p_document_id)
       and private.is_org_member(p_organization_id)
       and to_tsvector(
            'simple',
            public.normalize_knowledge_search_text(chunk.content)
       ) @@ query_terms.value
     order by similarity desc, chunk.document_id, chunk.chunk_index
     limit least(greatest(coalesce(p_match_count, 8), 1), 100);
$function$;

revoke all on function public.search_knowledge_chunks_lexical(uuid, text, integer, uuid)
    from public, anon;
grant execute on function public.search_knowledge_chunks_lexical(uuid, text, integer, uuid)
    to authenticated, service_role;

commit;
