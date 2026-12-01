# ADR — Cloud-native GitHub deployment without Docker

Date: 2026-11-30  
Status: **Accepted for the DANG Core deployment plan**  
Scope: Backend deployment architecture only

## Decision

The user's local machine is not required to build or run DANG Core. The deployment target is a cloud-hosted native Python service connected directly to the GitHub repository. Render is the initial provider and the repository-root `render.yaml` is the deployable Blueprint.

The API runs through the already implemented FastAPI factory:

```bash
python -m uvicorn dang.main:create_app --factory --host 0.0.0.0 --port $PORT
```

Render installs the root project with `python -m pip install .`. The root `pyproject.toml` already configures setuptools to package `apps/api/src`; no separate app-level pyproject or requirements file is required for this installation path.

## Revised deployment tree

This section supersedes the Docker-related entries in the earlier target tree. Docker is not a development, build, or deployment prerequisite.

```text
dang-core/
├── apps/
│   └── api/
│       └── src/dang/                 # Existing FastAPI application
├── worker/                           # Separate worker processes (future cloud services)
├── tests/
├── infra/
│   ├── cloud/
│   │   └── render/                   # Cloud deployment notes/configuration
│   ├── redis/                        # Only if separately approved and required
│   ├── deployment/
│   └── monitoring/
├── deploy/
│   └── egress-proxy/                 # Proxy artifacts; deploy independently of API
├── scripts/
├── docs/
│   └── operations/
│       └── RENDER_GITHUB_DEPLOYMENT.md
├── .github/workflows/                # CI and quality gates
├── .env.example
├── pyproject.toml
├── README.md
└── render.yaml
```

Do not add `Dockerfile`, `docker-compose.yml`, or `infra/docker/` to the target structure. If any are introduced in a future contribution, they are out of scope for this deployment decision and must not become required by CI or deployment.

## Deployment flow

```text
Developer pushes reviewed code
          |
          v
GitHub repository / selected branch
          |
          v
Render Blueprint reads render.yaml
          |
          v
Native Python build (pip install .)
          |
          v
Uvicorn starts dang.main:create_app --factory
          |
          v
Render health check: GET /health
          |
          v
Automatic deployment on commits after linked GitHub CI checks pass
```

## Safety and operational boundaries

- Render receives secrets through its Environment settings. The Blueprint uses `sync: false` for `SUPABASE_URL` and `SUPABASE_SECRET_KEY`; no secret is stored in Git.
- The existing approved Supabase project remains the source of truth. No replacement project is created.
- Optional recovery, knowledge, audio, AgentCore, conversation-memory and worker/scheduler features remain disabled in the initial Blueprint.
- The API service is stateless. Durable files and business data must live in approved external storage, not on an ephemeral service filesystem.
- The Blueprint provisions only the API. It does not provision Redis, ClamAV, OCR, embedding-model hosting, workers, or the Squid egress proxy.
- No database migration, production data write, external integration activation, production deployment, or PR merge is performed by this architecture change.
- Egress restrictions and the Squid acceptance gate remain mandatory before enabling remote tools.

## Rollout steps

1. Review and merge the deployment configuration through the existing pull-request process.
2. Connect the GitHub repository to Render and create a Blueprint from the intended production branch.
3. Enter the existing Supabase URL and server-side secret in Render's secret prompt.
4. Confirm native Python runtime, build command, start command, and `/health` check.
5. Verify deployment logs, `/health`, `/docs`, and authenticated test requests.
6. Confirm automatic deployment from a subsequent commit to the selected branch.
7. Add worker and supporting services only as separate, independently tested cloud services.

The step-by-step operator procedure is in `docs/operations/RENDER_GITHUB_DEPLOYMENT.md`.

## Trade-offs

- Render's native Python runtime removes the need for a local Docker engine and lets the cloud platform install dependencies.
- The selected `starter` plan is paid; a free service can be used for a temporary demonstration but may spin down when idle.
- Cloud hosting does not remove the need for production secrets management, database backups, observability, tenant isolation, egress controls, or worker lifecycle design.
