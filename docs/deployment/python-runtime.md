# Native Python Runtime Deployment

DANG runs directly on Linux with Python processes. Docker and Compose are not required.

## Host requirements

- Python 3.11 or newer
- PostgreSQL access through the canonical Supabase project
- Local BGE-M3 model files in `models/bge-m3` (1024-dimensional dense output)
- ClamAV daemon for mandatory malware scanning
- `ocrmypdf`, Tesseract, and the English, Persian, and Arabic Tesseract language packs for scanned PDFs
- Enough RAM for the BGE-M3 model and concurrent API/worker activity; measure on the target host before enabling ingestion concurrency

Install native document services on Ubuntu/Debian:

```bash
sudo apt-get update
sudo apt-get install -y clamav-daemon clamav-freshclam ocrmypdf tesseract-ocr tesseract-ocr-eng tesseract-ocr-fas tesseract-ocr-ara
sudo systemctl enable --now clamav-daemon clamav-freshclam
```

## Python environment

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[embedding]"
```

Place the BGE-M3 model files locally at `models/bge-m3`. The embedding process refuses to download model files at runtime, so it can run in an offline environment after the model is copied to the host.

Create `.env` from `.env.example`, then set the real server-only Supabase URL and secret key, a long random `DANG_EMBEDDING_API_KEY`, and the local paths. Never put the Supabase secret key in browser code. Keep all services bound to loopback unless a trusted reverse proxy and firewall are configured.

## Start the three Python processes

Run each command from the repository root with the same environment file loaded. Use systemd or the host's process supervisor to keep each process running and restart it on failure.

```bash
set -a; . ./.env; set +a
python -m dang.knowledge.embedding_server
```

In a second process:

```bash
set -a; . ./.env; set +a
uvicorn dang.app:create_app --factory --host 127.0.0.1 --port 8000
```

In a third process:

```bash
set -a; . ./.env; set +a
python -m dang.knowledge.worker_main
```

The embedding server exposes `GET /health` and the private `POST /embed` contract used by the API and worker. Keep its API key identical to `DANG_EMBEDDING_API_KEY` in the API/worker environment. The API and worker use the private Supabase Storage bucket and durable ingestion queue; do not expose service-role credentials to clients.

## Verify before enabling customer traffic

1. Confirm `GET http://127.0.0.1:8081/health` reports `model_loaded: true`.
2. Confirm ClamAV is reachable on `127.0.0.1:3310`.
3. Confirm OCR binaries and `eng+fas+ara` language data are installed.
4. Confirm the API health route and authenticated endpoints respond.
5. Upload a test PDF/DOCX/XLSX/CSV as a test tenant, wait for the worker to finish, and verify document status is `ready`.
6. Run a Persian, Arabic, and English retrieval query and verify that no other tenant's document can be returned.
7. Verify worker restart, lease expiry, retry, and terminal failure behavior before production use.

Do not enable the external integration provider workflows or customer traffic until the authenticated Gateway-to-Core-to-external integration provider path and approval gates have passed end-to-end tests.
