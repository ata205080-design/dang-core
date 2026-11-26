begin;

create or replace function public.begin_knowledge_document_ingestion(p_document_id uuid)
returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $function$
declare
    v_organization_id uuid;
begin
    update public.knowledge_documents
       set status = 'processing', updated_at = now()
     where id = p_document_id
       and status in ('pending', 'failed')
       and private.has_org_role(organization_id, array['owner','admin','manager','operator']::text[])
    returning organization_id into v_organization_id;

    if v_organization_id is null then
        raise exception 'Knowledge document is unavailable for ingestion' using errcode = '42501';
    end if;
    return v_organization_id;
end;
$function$;

create or replace function public.replace_knowledge_document_chunks(
    p_organization_id uuid,
    p_document_id uuid,
    p_chunks jsonb
)
returns integer
language plpgsql
security invoker
set search_path = pg_catalog, public, private, extensions
as $function$
declare
    v_count integer;
    v_distinct integer;
    v_inserted integer;
    v_min_ordinal integer;
    v_max_ordinal integer;
begin
    if not private.has_org_role(p_organization_id, array['owner','admin','manager','operator']::text[]) then
        raise exception 'Knowledge document permission denied' using errcode = '42501';
    end if;
    if p_chunks is null or jsonb_typeof(p_chunks) <> 'array' then
        raise exception 'Invalid knowledge chunk batch';
    end if;
    if jsonb_array_length(p_chunks) < 1 or jsonb_array_length(p_chunks) > 5000 then
        raise exception 'Invalid knowledge chunk batch';
    end if;
    if exists (
        select 1 from jsonb_array_elements(p_chunks) as entries(item)
         where jsonb_typeof(item) <> 'object'
            or coalesce(item->>'content', '') = ''
            or coalesce(item->>'embedding', '') = ''
            or coalesce(item->>'token_count', '') !~ '^[0-9]+$'
            or coalesce(item->>'ordinal', '') !~ '^[0-9]+$'
    ) then
        raise exception 'Knowledge chunk batch contains invalid entries';
    end if;

    select count(*),
           count(distinct (item->>'ordinal')::integer),
           min((item->>'ordinal')::integer),
           max((item->>'ordinal')::integer)
      into v_count, v_distinct, v_min_ordinal, v_max_ordinal
      from jsonb_array_elements(p_chunks) as entries(item);

    if v_count <> v_distinct or v_min_ordinal <> 0 or v_max_ordinal <> v_count - 1 then
        raise exception 'Knowledge chunk ordinals must be unique and contiguous';
    end if;

    if not exists (
        select 1 from public.knowledge_documents d
         where d.id = p_document_id
           and d.organization_id = p_organization_id
           and d.status = 'processing'
    ) then
        raise exception 'Knowledge document is not in processing state' using errcode = '42501';
    end if;

    delete from public.knowledge_chunks
     where organization_id = p_organization_id and document_id = p_document_id;

    insert into public.knowledge_chunks (
        organization_id, document_id, chunk_index, content, embedding, token_count, metadata
    )
    select p_organization_id, p_document_id,
           (item->>'ordinal')::integer, item->>'content',
           ((item->'embedding')::text)::extensions.vector,
           (item->>'token_count')::integer, '{}'::jsonb
      from jsonb_array_elements(p_chunks) as entries(item)
     order by (item->>'ordinal')::integer;

    get diagnostics v_inserted = row_count;
    if v_inserted <> v_count then
        raise exception 'Knowledge chunk replacement was incomplete';
    end if;

    update public.knowledge_documents
       set status = 'ready', updated_at = now()
     where id = p_document_id and organization_id = p_organization_id and status = 'processing';
    if not found then
        raise exception 'Knowledge document state changed during ingestion' using errcode = '40001';
    end if;
    return v_inserted;
end;
$function$;

create or replace function public.fail_knowledge_document_ingestion(p_document_id uuid)
returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, private
as $function$
begin
    update public.knowledge_documents
       set status = 'failed', updated_at = now()
     where id = p_document_id and status = 'processing'
       and private.has_org_role(organization_id, array['owner','admin','manager','operator']::text[]);
    return found;
end;
$function$;

create or replace function public.search_knowledge_chunks_v2(
    p_organization_id uuid,
    p_query_embedding extensions.vector(1024),
    p_match_count integer default 8,
    p_document_id uuid default null
)
returns table(chunk_id uuid, document_id uuid, content text, metadata jsonb, similarity real)
language sql
stable
security invoker
set search_path = pg_catalog, public, extensions, private
as $function$
    select kc.id, kc.document_id, kc.content, kc.metadata,
           (1 - (kc.embedding <=> p_query_embedding))::real
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and (p_document_id is null or kd.id = p_document_id)
       and kc.embedding is not null
       and private.is_org_member(p_organization_id)
     order by kc.embedding <=> p_query_embedding
     limit greatest(1, least(coalesce(p_match_count, 8), 200));
$function$;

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
        select websearch_to_tsquery('simple', btrim(p_query)) as tsq
    )
    select kc.id, kc.document_id, kc.content, kc.metadata,
           ts_rank_cd(to_tsvector('simple', kc.content), query_input.tsq)::real
      from public.knowledge_chunks kc
      join public.knowledge_documents kd
        on kd.id = kc.document_id and kd.organization_id = kc.organization_id
      cross join query_input
     where kc.organization_id = p_organization_id
       and kd.status = 'ready'
       and (p_document_id is null or kd.id = p_document_id)
       and to_tsvector('simple', kc.content) @@ query_input.tsq
       and private.is_org_member(p_organization_id)
     order by 5 desc, kc.id
     limit greatest(1, least(coalesce(p_match_count, 8), 200));
$function$;

revoke all on function public.begin_knowledge_document_ingestion(uuid) from public, anon;
revoke all on function public.replace_knowledge_document_chunks(uuid, uuid, jsonb) from public, anon;
revoke all on function public.fail_knowledge_document_ingestion(uuid) from public, anon;
revoke all on function public.search_knowledge_chunks_v2(uuid, extensions.vector, integer, uuid) from public, anon;
revoke all on function public.search_knowledge_chunks_lexical(uuid, text, integer, uuid) from public, anon;

grant execute on function public.begin_knowledge_document_ingestion(uuid) to authenticated;
grant execute on function public.replace_knowledge_document_chunks(uuid, uuid, jsonb) to authenticated;
grant execute on function public.fail_knowledge_document_ingestion(uuid) to authenticated;
grant execute on function public.search_knowledge_chunks_v2(uuid, extensions.vector, integer, uuid) to authenticated;
grant execute on function public.search_knowledge_chunks_lexical(uuid, text, integer, uuid) to authenticated;

commit;
