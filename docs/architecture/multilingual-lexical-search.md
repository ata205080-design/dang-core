# Multilingual lexical search normalization

The lexical search path normalizes common Arabic/Persian orthographic variants before PostgreSQL full-text tokenization:

- Arabic kaf \`ك\` to Persian kaf \`ک\`
- Arabic yeh \`ي\` and alef maksura \`ى\` to Persian yeh \`ی\`
- Alef forms \`أ\`, \`إ\`, and \`آ\` to plain alef \`ا\`
- Taa marbuta \`ة\` to Persian heh \`ه\`
- Repeated whitespace to one space, with leading/trailing whitespace removed

The \`ة\` to \`ه\` mapping is a search-recall normalization for mixed Persian/Arabic content, not a claim that the characters are linguistically identical. Original document content is preserved; normalization applies only to the search representation.

The SQL test exercises Persian and Arabic examples and whitespace normalization inside a rollback-only transaction.
