# Document extraction

The ingestion extractor supports UTF-8 text, Markdown, HTML, CSV, PDF, DOCX, XLSX, PPTX, JPEG/JPG and PNG. Legacy binary Office formats and macro-enabled documents are not accepted. JPEG/JPG and PNG are decoded and OCRed by the configured local Tesseract provider.

Input files are bounded by the raw upload size, expanded Office archive size, archive entry count, compression ratio, page/sheet/row/column/cell count, and extracted text size. Office ZIP entries are inspected without extracting them to disk; encrypted archives, symbolic links, unsafe paths, and suspicious compression ratios are rejected. PDF parsing rejects encrypted files and caps page count. Spreadsheet values are read in streaming mode and formulas are not executed.

CSV and spreadsheet content is normalized into row-oriented text. DOCX extracts paragraphs and table rows; PPTX extracts slide text and table rows. PDF extracts its text layer or uses the configured local PDF OCR path. Raster images are checked against their declared extension, decoded with bounded dimensions, normalized to RGB/PNG and passed to local Tesseract OCR.

The extractor does not replace malware scanning. Production ingestion runs ClamAV before extraction/OCR, embedding or persistence. Raster OCR defaults to a 20-million-pixel ceiling, a 2 MiB OCR output ceiling and a bounded Tesseract process timeout. Production deployments should isolate parsing workers with CPU, memory, concurrency and wall-clock limits.
