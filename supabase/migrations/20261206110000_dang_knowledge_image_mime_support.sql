begin;

do $migration$
begin
    update storage.buckets
       set public = false,
           allowed_mime_types = array(
               select distinct mime_type
                 from unnest(
                     coalesce(allowed_mime_types, array[]::text[])
                     || array['image/jpeg', 'image/png']::text[]
                 ) as allowed(mime_type)
                order by allowed.mime_type
           )
     where id = 'dang-knowledge';

    if not found then
        raise exception 'The private dang-knowledge Storage bucket must exist before image MIME support is enabled';
    end if;
end;
$migration$;

commit;
