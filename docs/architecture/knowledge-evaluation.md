# Multilingual retrieval evaluation

The offline evaluation harness measures the actual ranked results returned by the knowledge search service. It does not call an LLM to judge relevance, so the same dataset and ranking produce deterministic metrics.

Each case contains:

- A unique case ID
- An ISO 639 language code (initial benchmark buckets: \`fa\`, \`en\`, \`ar\`)
- A realistic user query in that language
- A mapping of judged chunk UUIDs to graded relevance (0–3)
- An optional document UUID filter

The evaluator reports macro-averaged metrics overall and separately by language:

- Recall@k: fraction of judged relevant chunks present in the top k
- Precision@k: relevant retrieved chunks divided by k
- MRR: reciprocal rank of the first relevant chunk
- nDCG@k: ranking quality using graded relevance

Use organization-owned test fixtures and judged chunk IDs. Do not place customer content, credentials, or production identifiers in public datasets. Keep benchmark corpora tenant-isolated and use a dedicated staging organization for live runs.

A production quality gate should set minimum thresholds per language, not only overall averages, so strong English results cannot conceal weak Persian or Arabic retrieval. Thresholds should be approved from a representative, human-judged corpus; no arbitrary pass threshold is hardcoded in the evaluator.
