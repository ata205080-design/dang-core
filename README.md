# dang-core

Private source repository for the DANG enterprise AI platform.

## Workflow Engine foundation

The tenant-scoped workflow coordinator, typed node adapters, and trusted manual/internal-event
trigger service are composed over
the existing shared Supabase client and AgentCore. The feature remains disabled by default:

```env
DANG_WORKFLOW_ENGINE_ENABLED=false
```

When enabled, the API constructs the persistence/admission coordinator. If the existing
AgentCore is also configured, it composes the typed executor adapters over that same
instance. This flag alone does not start a scheduler or execute nodes. The separate
`DANG_WORKFLOW_SCHEDULER_ENABLED=false` gate controls the durable wait-deadline poller;
when explicitly enabled alongside the engine, it releases due wait nodes through the
transactional Supabase RPC. It does not execute workflow nodes. The bounded lease-recovery RPC is implemented and tested: deterministic pure nodes may retry
within a fixed attempt budget, while expired agent/tool nodes are quarantined as unknown outcomes
and never replayed. The separately gated workflow worker, approval/operation reconciliation,
and end-to-end recovery execution remain required before workflow execution is available.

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
