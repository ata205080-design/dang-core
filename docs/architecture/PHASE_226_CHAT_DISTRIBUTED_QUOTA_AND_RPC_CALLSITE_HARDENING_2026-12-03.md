# Phase 226 — Chat Distributed Quota and RPC Callsite Hardening (2026-12-03)

Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified commit: `2abfe0f7388d5ca5ea1d6da22e9367c10b361759`

## Redis-backed quota

The Firebase/Gemini chat route now supports a shared Redis sliding-window quota instead of relying on process-local memory in normal operation.

- Default limit: 20 requests per minute per (organization, user).
- Redis Lua script atomically prunes expired events, checks the limit, inserts the current request and refreshes the TTL.
- The script uses Redis `TIME` so API workers do not depend on synchronized application clocks.
- Redis keys contain SHA-256 digests of organization/user identity; raw IDs are not placed in key names.
- Explicit `DANG_CHAT_QUOTA_REDIS_URL` takes precedence. A Redis/Rediss Celery broker URL can be reused when the explicit URL is absent.
- The process-local `InMemoryChatQuota` is available only with explicit `DANG_CHAT_ALLOW_IN_MEMORY_QUOTA=true`.
- If chat is enabled without Redis and without the explicit development override, app startup fails closed.
- A Redis quota backend failure returns HTTP 503; an exceeded quota returns HTTP 429.
- Redis connections use bounded connect/read timeouts and are closed by the application lifespan.

## Runtime verification

A disposable Redis 7 service is now part of Python Quality CI. The integration test verifies:
- 12 concurrent requests against a limit of 3 produce exactly 3 allowed and 9 rejected.
- Different user IDs and organization IDs do not share quota buckets.
- Key names do not expose raw Firebase UID or organization ID.
- Sliding-window keys receive the expected expiry.

The integration result on the verified commit:
`Redis chat quota integration passed: atomic concurrent limit, tenant/user isolation, hashed keys and expiry verified.`

## RPC callsite guard

A new AST-based source gate scans `apps/api/src/**/*.py` and requires RPC names to be fixed string literals at callsites. The one internal conversation-store dispatcher is narrowly exempted; all its callsites remain required to pass literals.

CI result:
- 61 RPC callsites.
- 61 unique RPC names.
- Zero dynamic RPC dispatch violations.

This reduces the risk of user-controlled or dynamically assembled RPC names reaching the Supabase REST adapter.

## CI evidence

Latest successful runs on the verified commit:
- Python Quality: `47130274969`
- Durable Run PostgreSQL Contract: `47130275140`
- Squid Egress Proxy Runtime: `47130275098`
- Google Play RTDN Ordering SQL: `47130265913`

Python Quality:
- 1,175 Python tests passed.
- 85 SQL contract tests passed.
- Ruff passed.
- 53 active SQL migrations and 32 SQL test files remain covered by CI.
- SECURITY DEFINER audit: 56 functions.
- Feature table RLS audit: 20 tables.
- RPC literal gate: 61 callsites.
- Redis concurrency/isolation integration: passed.

## Remaining production blockers

This work does not make the chat route production-ready by itself:
1. Firebase membership still uses the temporary environment allow-list; a database-backed membership resolver is blocked by the Firebase UID TEXT vs Supabase UUID identity mismatch.
2. The canonical clean-install baseline remains `NOT READY`.
3. Baseline-owned core-table RLS policies and full constraints/FK/delete contracts remain unverified.
4. Firebase token revocation checking and deployment credentials still require an explicit production configuration review.

No production database was touched. No deployment, merge, or billing activation occurred.
