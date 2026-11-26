# Knowledge retrieval evaluation

The offline evaluator exercises the same hybrid search interface used by Agent Core. Each case contains an organization, a query, a language label and the set of relevant chunk IDs.

The report includes:

- Recall@K: fraction of known relevant chunks retrieved
- Precision@K: fraction of the top K results that are relevant
- MRR: reciprocal rank of the first relevant result
- nDCG@K: relevance-aware ranking quality
- Degraded query count: searches where a retrieval channel failed but fallback retrieval continued
- Per-language breakdown and overall averages

Evaluation datasets should be curated and versioned separately from production customer data. Use synthetic or explicitly approved, anonymized examples. Include Persian, Arabic and English queries, spelling variants, paraphrases, long queries and organization-boundary negative cases.

Initial acceptance targets for a curated release dataset:

- Recall@5 >= 0.90
- MRR@5 >= 0.80
- nDCG@5 >= 0.85
- Cross-tenant leakage = 0

These are release targets, not claims about current measured performance. The evaluator does not fabricate relevance labels; every case must identify at least one verified relevant chunk.
