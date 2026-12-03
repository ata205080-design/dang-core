begin;

-- Extend the existing private knowledge bucket without weakening its current
-- allowlist or replacing the tenant-path RLS policies.
do $mime_allowlist$
declare
    v_updated integer;
begin
    update storage.buckets
       set allowed_mime_types = (
           select array_agg(distinct mime_type order by mime_type)
             from unnest(
                 coalesce(allowed_mime_types, '{}'::text[])
                 || array[
                     'application/vnd.openxmlformats-officedocument.presentationml.presentation',
                     'image/jpeg',
                     'image/png'
                 ]::text[]
             ) as allowed(mime_type)
       )
     where id = 'dang-knowledge';

    get diagnostics v_updated = row_count;
    if v_updated <> 1 then
        raise exception 'Expected exactly one dang-knowledge bucket, updated % rows', v_updated;
    end if;
end;
$mime_allowlist$;

commit;
