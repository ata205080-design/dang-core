begin;

create or replace function public.get_knowledge_document_status(
    p_organization_id uuid,
    p_document_id uuid
)
returns table (
    document_id uuid,
    document_status text,
    job_status text,
    attempts integer,
    last_error_code text,
    updated_at timestamptz
)
language sql
stable
security definer
set search_path = ''
as $function$
    select
        document.id,
        document.status,
        job.status,
        coalesce(job.attempts, 0),
        job.last_error_code,
        document.updated_at
    from public.knowledge_documents document
    left join public.knowledge_ingestion_jobs job
      on job.organization_id = document.organization_id
     and job.document_id = document.id
    where p_organization_id is not null
      and p_document_id is not null
      and auth.uid() is not null
      and private.is_org_member(p_organization_id)
      and document.organization_id = p_organization_id
      and document.id = p_document_id;
$function$;

revoke all on function public.get_knowledge_document_status(uuid, uuid)
    from public, anon;
grant execute on function public.get_knowledge_document_status(uuid, uuid)
    to authenticated;

commit;
