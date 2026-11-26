# Document extraction

The ingestion extractor supports UTF-8 text, Markdown, HTML, CSV, PDF, DOCX and XLSX. Legacy binary Office formats, macro-enabled documents, images and OCR are not accepted by this pipeline.

Input files are bounded by the raw upload size, expanded Office archive size, archive entry count, compression ratio, page/sheet/row/column/cell count, and extracted text size. Office ZIP entries are inspected without extracting them to disk; encrypted archives, symbolic links, unsafe paths, and suspicious compression ratios are rejected. PDF parsing rejects encrypted files and caps page count. Spreadsheet values are read in streaming mode and formulas are not executed.

CSV and spreadsheet content is normalized into row-oriented text. DOCX extracts paragraphs and table rows. PDF extracts its text layer only; scanned PDFs require a separately reviewed OCR service and are not silently treated as searchable.

The extractor does not replace malware scanning. Production deployments should run uploaded files through an approved malware scanning service before ingestion and should isolate parsing workers with CPU, memory, and wall-clock limits.
