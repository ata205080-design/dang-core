begin;

do $$
declare
    normalized text;
begin
    normalized := public.normalize_knowledge_search_text(
        E'  كتاب يوني مي رود إدارة  '
    );
    if normalized <> 'کتاب یونی می رود اداره' then
        raise exception 'Persian/Arabic normalization mismatch: %', normalized;
    end if;

    normalized := public.normalize_knowledge_search_text(
        E'إدارة الموارد البشرية'
    );
    if normalized <> 'اداره الموارد البشرية' then
        raise exception 'Arabic normalization mismatch: %', normalized;
    end if;

    normalized := public.normalize_knowledge_search_text(
        E'  كِتاب\tيوني\nمي رود  '
    );
    if normalized <> 'کِتاب یونی می رود' then
        raise exception 'Whitespace or Arabic letter normalization mismatch: %', normalized;
    end if;
end;
$$;

rollback;
