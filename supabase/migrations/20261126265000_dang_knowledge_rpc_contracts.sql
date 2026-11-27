begin;

create or replace function public.create_knowledge_document(
    p_organization_id uuid,
    p_document_id uuid,
    p_title text,
    p_source_uri text,
    p_content_hash text,
    p_metadata jsonb
)
returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
begin
    if auth.uid() is null
       or p_organization_id is null
       or p_document_id is null
       or not private.has_org_role(
            p_organization_id,
            array['owner', 'admin', 'manager', 'operator']
       ) then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;

    if p_title is null
       or char_length(btrim(p_title)) not between 1 and 300
       or p_content_hash is null
       or p_content_hash !~ '^[0-9a-f]{64}$'
       or p_metadata is null
       or jsonb_typeof(p_metadata) <> 'object'
       or p_source_uri is null
       or p_source_uri !~ (
            '^' || p_organization_id::text || '/' || p_document_id::text || '/[^/]+$'
       ) then
        raise invalid_parameter_value using message = 'Knowledge document metadata is invalid';
    end if;

    insert into public.knowledge_documents (
        id,
        organization_id,
        title,
        source_type,
        source_uri,
        content_hash,
        status,
        metadata,
        created_by,
        updated_at
    )
    values (
        p_document_id,
        p_organization_id,
        btrim(p_title),
        'file',
        p_source_uri,
        p_content_hash,
        'pending',
        p_metadata,
        auth.uid(),
        now()
    );

    return p_document_id;
end;
$function$;

create or replace function public.begin_knowledge_document_ingestion(
    p_document_id uuid
)
returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_organization_id uuid;
begin
    if auth.uid() is null or p_document_id is null then
        raise insufficient_privilege using message = 'Knowledge document permission denied';
    end if;

    update public.knowledge_documents document
       set status = 'processing',
           updated_at = now()
     where document.id = p_document_id
       and document.created_by = auth.uid()
       and document.status in ('pending', 'processing', 'failed', 'ready')
       and private.has_org_role(
            document.organization_id,
            array['owner', 'admin', 'manager', 'operator']
       )
    returning document.organization_id into v_organization_id;

    if v_organization_id is null then
        raise insufficient_privilege using message = 'Knowledge document is unavailable';
    end if;

    return v_organization_id;
end;
$function$;

create or replace function public.fail_knowledge_document_ingestion(
    p_document_id uuid
)
returns boolean
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_updated integer;
begin
    if auth.uid() is null or p_document_id is null then
        return false;
    end if;

    update public.knowledge_documents document
       set status = 'failed',
           updated_at = now()
     where document.id = p_document_id
       and document.created_by = auth.uid()
       and document.status = 'processing'
       and private.has_org_role(
            document.organization_id,
            array['owner', 'admin', 'manager', 'operator']
       );

    get diagnostics v_updated = row_count;
    return v_updated = 1;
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
set search_path = pg_catalog, public, extensions, private, auth
as $function$
declare
    v_document_creator uuid;
    v_expected_dimensions integer;
    v_chunk jsonb;
    v_ordinal integer;
    v_content text;
    v_token_count integer;
    v_embedding extensions.vector;
    v_metadata jsonb;
    v_seen_ordinals integer[] := array[]::integer[];
begin
    if auth.uid() is null
       or p_organization_id is null
       or p_document_id is null
       or not private.has_org_role(
            p_organization_id,
            array['owner', 'admin', 'manager', 'operator']
       ) then
        raise insufficient_privilege using message = 'Knowledge chunk replacement is not permitted';
    end if;

    if p_chunks is null
       or jsonb_typeof(p_chunks) is distinct from 'array'
       or jsonb_array_length(p_chunks) not between 1 and 5000 then
        raise invalid_parameter_value using message = 'Knowledge chunk array is invalid';
    end if;

    select document.created_by
      into v_document_creator
      from public.knowledge_documents document
     where document.id = p_document_id
       and document.organization_id = p_organization_id
       and document.status = 'processing'
     for update;

    if v_document_creator is null or v_document_creator <> auth.uid() then
        raise insufficient_privilege using message = 'Knowledge document is unavailable';
    end if;

    select attribute.atttypmod
      into v_expected_dimensions
      from pg_attribute attribute
     where attribute.attrelid = 'public.knowledge_chunks'::regclass
       and attribute.attname = 'embedding'
       and not attribute.attisdropped;

    for v_chunk in select value from jsonb_array_elements(p_chunks)
    loop
        if jsonb_typeof(v_chunk) is distinct from 'object'
           or jsonb_typeof(v_chunk->'embedding') is distinct from 'array'
           or jsonb_typeof(v_chunk->'content') is distinct from 'string'
           or jsonb_typeof(v_chunk->'ordinal') is distinct from 'number' then
            raise invalid_parameter_value using message = 'Knowledge chunk payload is invalid';
        end if;

        v_ordinal := (v_chunk->>'ordinal')::integer;
        v_content := v_chunk->>'content';
        v_token_count := coalesce((v_chunk->>'token_count')::integer, 0);
        v_embedding := (v_chunk->'embedding')::text::extensions.vector;
        v_metadata := coalesce(v_chunk->'metadata', '{}'::jsonb);

        if v_ordinal is null
           or v_ordinal < 0
           or v_ordinal = any(v_seen_ordinals)
           or v_content is null
           or char_length(btrim(v_content)) = 0
           or v_token_count < 0
           or v_embedding is null
           or jsonb_typeof(v_metadata) is distinct from 'object'
           or (
                v_expected_dimensions > 0
                and extensions.vector_dims(v_embedding) <> v_expected_dimensions
           ) then
            raise invalid_parameter_value using message = 'Knowledge chunk fields are invalid';
        end if;

        v_seen_ordinals := array_append(v_seen_ordinals, v_ordinal);
    end loop;

    delete from public.knowledge_chunks chunk
     where chunk.organization_id = p_organization_id
       and chunk.document_id = p_document_id;

    for v_chunk in select value from jsonb_array_elements(p_chunks)
    loop
        insert into public.knowledge_chunks (
            organization_id,
            document_id,
            chunk_index,
            content,
            embedding,
            token_count,
            metadata
        )
        values (
            p_organization_id,
            p_document_id,
            (v_chunk->>'ordinal')::integer,
            v_chunk->>'content',
            (v_chunk->'embedding')::text::extensions.vector,
            coalesce((v_chunk->>'token_count')::integer, 0),
            coalesce(v_chunk->'metadata', '{}'::jsonb)
        );
    end loop;

    update public.knowledge_documents
       set status = 'ready',
           updated_at = now()
     where id = p_document_id
       and organization_id = p_organization_id;

    return (
        select count(*)::integer
          from public.knowledge_chunks chunk
         where chunk.organization_id = p_organization_id
           and chunk.document_id = p_document_id
    );
end;
$function$;

create or replace function public.search_knowledge_chunks_v2(
    p_organization_id uuid,
    p_query_embedding extensions.vector,
    p_match_count integer default 8,
    p_document_id uuid default null
)
returns table (
    chunk_id uuid,
    document_id uuid,
    content text,
    metadata jsonb,
    similarity real
)
language sql
stable
security invoker
set search_path = pg_catalog, public, extensions, private
as $function$
    select
        chunk.id as chunk_id,
        chunk.document_id,
        chunk.content,
        chunk.metadata,
        (1 - (chunk.embedding <=> p_query_embedding))::real as similarity
      from public.knowledge_chunks chunk
      join public.knowledge_documents document
        on document.id = chunk.document_id
       and document.organization_id = chunk.organization_id
     where p_organization_id is not null
       and p_query_embedding is not null
       and coalesce(p_match_count, 8) between 1 and 100
       and chunk.organization_id = p_organization_id
       and document.organization_id = p_organization_id
       and document.status = 'ready'
       and chunk.embedding is not null
       and extensions.vector_dims(chunk.embedding) = extensions.vector_dims(p_query_embedding)
       and (p_document_id is null or chunk.document_id = p_document_id)
       and private.is_org_member(p_organization_id)
     order by chunk.embedding <=> p_query_embedding,
              chunk.document_id,
              chunk.chunk_index
     limit least(greatest(coalesce(p_match_count, 8), 1), 100);
$function$;

revoke all on function public.create_knowledge_document(uuid, uuid, text, text, text, jsonb)
    from public, anon;
revoke all on function public.begin_knowledge_document_ingestion(uuid)
    from public, anon;
revoke all on function public.fail_knowledge_document_ingestion(uuid)
    from public, anon;
revoke all on function public.replace_knowledge_document_chunks(uuid, uuid, jsonb)
    from public, anon;
revoke all on function public.search_knowledge_chunks_v2(uuid, extensions.vector, integer, uuid)
    from public, anon;

grant execute on function public.create_knowledge_document(uuid, uuid, text, text, text, jsonb)
    to authenticated, service_role;
grant execute on function public.begin_knowledge_document_ingestion(uuid)
    to authenticated, service_role;
grant execute on function public.fail_knowledge_document_ingestion(uuid)
    to authenticated, service_role;
grant execute on function public.replace_knowledge_document_chunks(uuid, uuid, jsonb)
    to authenticated, service_role;
grant execute on function public.search_knowledge_chunks_v2(uuid, extensions.vector, integer, uuid)
    to authenticated, service_role;

commit;
