create or replace function public.normalize_knowledge_search_text(p_value text)
returns text
language sql
immutable
parallel safe
set search_path = pg_catalog
as $$
    select btrim(
        regexp_replace(
            translate(
                lower(coalesce(p_value, '')),
                'كيىأإآة',
                'کییاااه'
            ),
            '[[:space:]]+',
            ' ',
            'g'
        )
    );
$$;

comment on function public.normalize_knowledge_search_text(text) is
    'Normalizes common Arabic/Persian search variants for lexical retrieval; not a linguistic transliteration.';
