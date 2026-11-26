# Persian and Arabic lexical search normalization

The lexical retrieval RPC normalizes query text and indexed chunk content symmetrically before PostgreSQL full-text tokenization.

Normalization includes:

- Arabic Kaf \`ك\` to Persian Kaf \`ک\`
- Arabic Yeh/Alef Maksura \`ي\` and \`ى\` to Persian Yeh \`ی\`
- Arabic Alef variants \`أ\`, \`إ\`, and \`آ\` to \`ا\`
- Removal of Arabic vowel marks and tatweel
- Conversion of Zero Width Non-Joiner to a token boundary
- Lowercasing and surrounding whitespace trimming

A GIN expression index supports the normalized \`to_tsvector('simple', ...)\` expression. Dense embeddings are not normalized or rewritten; original user text remains the semantic query input. The migration is additive and must be applied only after the knowledge persistence migration on a disposable validation database first.

Run \`supabase/tests/knowledge_search_normalization.sql\` after applying migrations to validate Persian and Arabic equivalence behavior.
