begin;

do $test$
declare
    v_public boolean;
    v_allowed_mime_types text[];
begin
    select public, allowed_mime_types
      into v_public, v_allowed_mime_types
      from storage.buckets
     where id = 'dang-knowledge';

    if not found then
        raise exception 'The dang-knowledge bucket is missing';
    end if;
    if v_public then
        raise exception 'The dang-knowledge bucket must remain private';
    end if;
    if not (v_allowed_mime_types @> array['image/jpeg', 'image/png']::text[]) then
        raise exception 'The dang-knowledge bucket must allow JPEG and PNG images';
    end if;
    if not (v_allowed_mime_types @> array['application/pdf', 'text/plain']::text[]) then
        raise exception 'Existing document MIME types must be preserved';
    end if;
end;
$test$;

rollback;
