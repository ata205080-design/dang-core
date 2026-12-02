begin;

do $assert$
declare
    v_bucket storage.buckets%rowtype;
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
    if not (
        v_bucket.allowed_mime_types @> array[
            'application/vnd.openxmlformats-officedocument.wordprocessingml.presentation',
            'image/jpeg',
            'image/png'
        ]::text[]
    ) then
        raise exception 'PPTX, JPEG, and PNG must be accepted by private knowledge storage';
    end if;
end;
$assert$;

rollback;
