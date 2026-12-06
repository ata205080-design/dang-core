begin;

do $privileges$
declare
    v_table regclass;
    v_privilege text;
    v_role text;
begin
    foreach v_table in array array[
        'public.knowledge_documents'::regclass,
        'public.knowledge_chunks'::regclass
    ]
    loop
        foreach v_role in array array['anon', 'authenticated']
        loop
            foreach v_privilege in array array['TRUNCATE', 'REFERENCES', 'TRIGGER']
            loop
                if has_table_privilege(v_role, v_table, v_privilege) then
                    raise exception '% unexpectedly has % on %',
                        v_role, v_privilege, v_table;
                end if;
            end loop;
        end loop;
    end loop;
end;
$privileges$;

rollback;

-- This regression test is executed after the additive privilege-hardening migration.

-- Regression fixture intentionally follows the legacy-grant simulation in CI.
