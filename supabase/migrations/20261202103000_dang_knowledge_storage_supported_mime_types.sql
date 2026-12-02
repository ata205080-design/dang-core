begin;

-- Keep Storage upload policy aligned with DocumentTextExtractor.SUPPORTED_TYPES.
-- The bucket remains private; tenant isolation is enforced by Storage RLS.
update storage.buckets
   set allowed_mime_types = array[
       'text/plain',
       'text/markdown',
       'text/x-markdown',
       'text/html',
       'text/csv',
       'application/csv',
       'application/pdf',
       'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
       'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
       'application/vnd.openxmlformats-officedocument.presentationml.presentation',
       'image/jpeg',
       'image/png'
   ]::text[]
 where id = 'dang-knowledge'
   and public is false;

do $check$
begin
    if not exists (
        select 1
          from storage.buckets
         where id = 'dang-knowledge'
           and public is false
           and allowed_mime_types @> array[
               'application/vnd.openxmlformats-officedocument.presentationml.presentation',
               'image/jpeg',
               'image/png'
           ]::text[]
    ) then
        raise exception 'Private knowledge bucket MIME allowlist is missing supported document formats';
    end if;
end;
$check$;

commit;
