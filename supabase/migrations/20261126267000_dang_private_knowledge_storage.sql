begin;

insert into storage.buckets (
    id, name, public, file_size_limit, allowed_mime_types
)
values (
    'dang-knowledge',
    'dang-knowledge',
    false,
    104857600,
    array[
        'text/plain',
        'text/markdown',
        'text/x-markdown',
        'text/html',
        'text/csv',
        'application/csv',
        'application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    ]::text[]
)
on conflict (id) do update
set name = excluded.name,
    public = false,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists dang_knowledge_select_member on storage.objects;
drop policy if exists dang_knowledge_insert_operator on storage.objects;
drop policy if exists dang_knowledge_update_operator on storage.objects;
drop policy if exists dang_knowledge_delete_operator on storage.objects;

-- Remove the earlier bootstrap policies before installing the canonical policy set.
drop policy if exists dang_knowledge_objects_insert on storage.objects;
drop policy if exists dang_knowledge_objects_select on storage.objects;
drop policy if exists dang_knowledge_objects_delete on storage.objects;

create policy dang_knowledge_select_member
on storage.objects for select to authenticated
using (
    bucket_id = 'dang-knowledge'
    and cardinality(storage.foldername(name)) = 2
    and case
        when (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
         and (storage.foldername(name))[2] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        then private.is_org_member(((storage.foldername(name))[1])::uuid)
        else false
    end
);

create policy dang_knowledge_insert_operator
on storage.objects for insert to authenticated
with check (
    bucket_id = 'dang-knowledge'
    and cardinality(storage.foldername(name)) = 2
    and case
        when (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
         and (storage.foldername(name))[2] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        then private.has_org_role(
            ((storage.foldername(name))[1])::uuid,
            array['owner', 'admin', 'manager', 'operator']
        )
        else false
    end
);

create policy dang_knowledge_update_operator
on storage.objects for update to authenticated
using (
    bucket_id = 'dang-knowledge'
    and cardinality(storage.foldername(name)) = 2
    and case
        when (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
         and (storage.foldername(name))[2] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        then private.has_org_role(
            ((storage.foldername(name))[1])::uuid,
            array['owner', 'admin', 'manager', 'operator']
        )
        else false
    end
)
with check (
    bucket_id = 'dang-knowledge'
    and cardinality(storage.foldername(name)) = 2
    and case
        when (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
         and (storage.foldername(name))[2] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        then private.has_org_role(
            ((storage.foldername(name))[1])::uuid,
            array['owner', 'admin', 'manager', 'operator']
        )
        else false
    end
);

create policy dang_knowledge_delete_operator
on storage.objects for delete to authenticated
using (
    bucket_id = 'dang-knowledge'
    and cardinality(storage.foldername(name)) = 2
    and case
        when (storage.foldername(name))[1] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
         and (storage.foldername(name))[2] ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        then private.has_org_role(
            ((storage.foldername(name))[1])::uuid,
            array['owner', 'admin', 'manager', 'operator']
        )
        else false
    end
);

grant select, insert, update, delete on storage.objects to authenticated;

commit;
