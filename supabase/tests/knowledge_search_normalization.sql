do $test$
declare
    normalized text;
    searchable tsvector;
    query_terms tsquery;
begin
    normalized := private.normalize_knowledge_search_text(
        'كِتاب يَومى می‌رود إدارة'
    );

    if normalized <> 'کتاب یومی می رود اداره' then
        raise exception 'Persian/Arabic normalization mismatch: %', normalized;
    end if;

    searchable := to_tsvector(
        'simple',
        private.normalize_knowledge_search_text('سیاست مرخصی کارمندان')
    );
    query_terms := websearch_to_tsquery(
        'simple',
        private.normalize_knowledge_search_text('سیاستِ مرخصی')
    );

    if not searchable @@ query_terms then
        raise exception 'Persian normalized lexical query did not match expected text';
    end if;

    searchable := to_tsvector(
        'simple',
        private.normalize_knowledge_search_text('إدارة الموارد البشرية')
    );
    query_terms := websearch_to_tsquery(
        'simple',
        private.normalize_knowledge_search_text('ادارة الموارد البشرية')
    );

    if not searchable @@ query_terms then
        raise exception 'Arabic normalized lexical query did not match expected text';
    end if;
end;
$test$;
