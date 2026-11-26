# Searchable PDF OCR

The knowledge runtime runs OCRmyPDF on PDF uploads after the original bytes pass ClamAV scanning and before text extraction. The command is invoked directly without a shell, in a unique temporary directory, with one worker, bounded input/output sizes, and a hard timeout.

The default language pack selection is \`eng+fas+ara\` (English, Persian, Arabic). Configure \`DANG_OCR_LANGUAGES\` to match the installed Tesseract trained data. OCRmyPDF is configured with \`--skip-text\`, so pages that already contain a text layer are preserved while image-only pages are OCR-processed; deskew and rotation correction are enabled.

Required deployment dependencies:

- OCRmyPDF executable configured by \`DANG_OCRMYPDF_BIN\` (defaults to \`ocrmypdf\`)
- Tesseract OCR engine and trained data for every configured language
- Ghostscript and the native dependencies required by the installed OCRmyPDF release

Runtime settings:

- \`DANG_OCR_LANGUAGES\`: default \`eng+fas+ara\`
- \`DANG_OCR_TIMEOUT_SECONDS\`: default \`180\`
- \`DANG_OCR_MAX_OUTPUT_BYTES\`: default \`104857600\`

OCR runs on the API worker in this implementation. Production deployment must isolate OCR workers with CPU, memory, process-count, temporary-disk, and wall-clock limits. For high-volume deployments, move this same processor behind a durable job queue without changing the knowledge pipeline contract. OCR output is temporary and is not persisted as a replacement for the original uploaded object.
