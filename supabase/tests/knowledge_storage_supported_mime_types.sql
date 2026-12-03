begin;

do $assert$
declare
    v_bucket storage.buckets%rowtype;
    v_expected_mime_types text[] := array[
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
    ]::text[];
begin
    select * into v_bucket
      from storage.buckets
     where id = 'dang-knowledge';

    if not found then
        raise exception 'Private knowledge bucket is missing';
    end if;
    if v_bucket.public is distinct from false then
        raise exception 'Knowledge bucket must remain private';
    end if;
    if v_bucket.allowed_mime_types is distinct from v_expected_mime_types then
        raise exception 'Knowledge bucket MIME allowlist differs from the application-supported 12-format contract';
    end if;
end;
$assert$;

rollback;
