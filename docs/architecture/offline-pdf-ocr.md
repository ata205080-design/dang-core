# Offline PDF OCR

DANG supports two local OCR modes, selected with \`DANG_OCR_ENGINE\`:

- \`ocrmypdf\` (default): runs OCRmyPDF with \`--skip-text\`, deskew, rotation correction and one worker. It preserves existing text layers and creates a searchable PDF for scanned pages.
- \`tesseract\`: renders only PDF pages without embedded text using PyMuPDF and invokes the Tesseract CLI without a shell. This mode is useful on deployments where OCRmyPDF/Ghostscript are not installed.

Common settings:

- \`DANG_OCR_LANGUAGES\`: installed Tesseract language packs, default \`eng+fas+ara\`
- \`DANG_OCR_TIMEOUT_SECONDS\`: per-document OCR timeout
- \`DANG_OCR_MAX_PAGES\`: maximum pages accepted for OCR
- \`DANG_OCR_MAX_OUTPUT_BYTES\`: maximum generated PDF or per-page text output
- \`DANG_OCRMYPDF_BIN\`: OCRmyPDF executable, default \`ocrmypdf\`
- \`DANG_TESSERACT_BIN\`: Tesseract executable, default \`tesseract\`
- \`DANG_OCR_DPI\`: Tesseract page rendering resolution, default 200

Both modes are offline. OCR is performed only after ClamAV scanning. The OCRmyPDF adapter validates input and output PDFs, page counts, output text, file sizes and timeouts; it uses no shell and terminates the child process group on POSIX timeout. The Tesseract page adapter caps rendered pixels, OCR page count, process time and output bytes.

Raster image OCR validates JPEG/PNG magic against the filename extension, rejects animated or over-limit images, applies EXIF orientation, normalizes the image and invokes Tesseract without a shell. Image OCR uses a 60-second process timeout and a 2 MiB recognized-text ceiling. The default upload limit remains 10 MiB.

The runtime moves CPU-bound document extraction to a worker thread. Install Tesseract and the required language packs on the API host even when OCRmyPDF is selected, because raster-image OCR uses Tesseract in both modes; the Python package alone does not install system binaries or language data.
