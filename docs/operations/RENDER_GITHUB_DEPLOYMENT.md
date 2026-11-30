# Deploy DANG Core to Render from GitHub (without Docker)

## Decision

DANG Core is deployed as a **native Python web service**. Render installs Python dependencies from the repository's root `pyproject.toml`, then starts the existing FastAPI factory. No local Docker installation, Dockerfile, docker-compose, container build, or local server is required.

The current application package is installed from `apps/api/src` by the root setuptools configuration. The production ASGI factory is `dang.main:create_app`.

## What Render runs

- Build: `python -m pip install --upgrade pip && python -m pip install .`
- Start: `python -m uvicorn dang.main:create_app --factory --host 0.0.0.0 --port $PORT`
- Health check: `GET /health`
- Source of configuration: Render environment variables; secrets are not committed to GitHub.
- Persistent business data: the configured Supabase project, not the web service's local filesystem.

The Blueprint intentionally starts optional AI, knowledge, audio, recovery, and worker subsystems disabled. Enable them only after their required provider credentials, resource requirements, security controls, and acceptance tests are verified.

## Step-by-step deployment

1. Push the reviewed code and `render.yaml` to the GitHub branch you intend to deploy. For production, use the protected production branch after the pull request has been reviewed and merged; do not point production at an unfinished feature branch.
2. Sign in to Render and connect the GitHub account that can access `ata205080-design/dang-core`. Grant access to this repository.
3. In Render, choose **New → Blueprint** and select `ata205080-design/dang-core` and the intended branch. Render detects the root `render.yaml`.
4. Review the Blueprint before creating resources. Confirm the service is a **Python native runtime**, not Docker. The service is named `dang-core-api`.
5. When prompted for the two `sync: false` variables, enter:
   - `SUPABASE_URL`: the URL of the existing approved DANG Supabase project.
   - `SUPABASE_SECRET_KEY`: the server-side secret key for that same project. Never use a publishable/anon key here, and never put this value in source code, commits, logs, or client apps.
6. Create the Blueprint. Render provisions the Python environment, installs the project, and runs the start command. Watch the build and deploy logs.
7. When deployment reports healthy, open the service URL and verify `/health` returns HTTP 200. Then verify `/docs` loads and perform authenticated API smoke tests using a test account and test organization.
8. After the initial deployment, each commit pushed to the selected branch triggers an automatic deploy **after the linked GitHub CI checks pass**. Render keeps the previous successful deploy serving traffic if a new build or health check fails.
9. Keep production secrets in Render's Environment settings. When adding a new secret later, add it manually in Render and redeploy; do not commit it to `.env`, `.env.example`, or `render.yaml`.

## Important operational constraints

- The `starter` plan is a paid Render compute plan. A Free plan can be selected in Render for a temporary proof-of-concept, but free web services can spin down after inactivity and are not appropriate for dependable production availability.
- The service is stateless. Do not store uploaded documents, model weights, sessions, or durable jobs on its local filesystem. Use Supabase/object storage or a separately designed persistent service.
- This Blueprint deploys the HTTP API only. It does **not** deploy the knowledge worker, operation worker, scheduler, Redis, ClamAV, OCR binaries, local embedding model, or Squid proxy. Those components require separate cloud services and explicit resource/security design before their feature flags are enabled.
- The existing egress security gate remains unchanged. Do not enable remote-tool egress or claim network isolation until the proxy/network acceptance phase has passed.
- This deployment guide does not apply database migrations, change Supabase data, enable external integrations, or authorize production deployment by itself.

## Rollback

In Render, open the service's Events/Deploys history and redeploy the last known-good deploy. Revert the offending Git commit on the deployment branch if the source change itself must be removed. Do not roll back database migrations automatically; database rollback requires its own reviewed recovery plan.
