# dang-core

Private source repository for the DANG enterprise AI platform.

## Workflow Engine foundation

The tenant-scoped workflow definition/admission coordinator is composed over the same
Supabase client as the API runtime. It remains disabled by default:

```env
DANG_WORKFLOW_ENGINE_ENABLED=false
```

Enabling this flag only constructs the persistence/admission service. It does not
start a scheduler, poll workflow runs, execute nodes, or activate external side effects.
Workflow execution remains unavailable until the typed AgentCore/Harness and
ToolDispatcher/approval/Operations Outbox adapters, recovery tests, and a separately
gated worker are completed.

## Coordinated worker service

Install the API package and run the root worker entrypoint from the repository root:

```bash
pip install -e ".[dev]"
python -m worker.main
```

The entrypoint reuses the existing FastAPI application lifespan and shared runtime. The
existing operation outbox and knowledge schedulers remain controlled by their existing
environment flags; this entrypoint does not turn them on automatically.

Account deletion is destructive and remains disabled by default. It requires both
`DANG_ACCOUNT_DELETION_WORKER_ENABLED=true` and
`DANG_ACCOUNT_DELETION_EXECUTION_ENABLED=true`. Do not enable either in production
until the deletion adapters, preflight, retention rules, and operational approval have
been verified. The worker exits cleanly on SIGINT/SIGTERM where supported.
