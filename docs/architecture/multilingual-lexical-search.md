# Multilingual lexical retrieval

The lexical RAG path uses PostgreSQL full-text search with the \`simple\` configuration and a GIN expression index over normalized content.

Normalization is search-only; original chunk text is preserved:

- Arabic kaf \`ك\` becomes Persian kaf \`ک\`
- Arabic yeh \`ي\` and alef maksura \`ى\` become Persian yeh \`ی\`
- Alef forms \`أ\`, \`إ\`, and \`آ\` become plain alef \`ا\`
- Taa marbuta \`ة\` becomes Persian heh \`ه\`
- Repeated whitespace is collapsed

The lexical RPC is SECURITY INVOKER, requires an active organization membership, restricts documents to \`ready\`, enforces organization and optional document filters, and caps result count at 100. The API repository consumes the stable \`chunk_id\`, \`document_id\`, \`content\`, \`metadata\`, and \`similarity\` result contract.

The PostgreSQL integration test verifies Persian search, Arabic search, common letter normalization and tenant isolation against seeded rows. It runs in a rollback-only transaction.
