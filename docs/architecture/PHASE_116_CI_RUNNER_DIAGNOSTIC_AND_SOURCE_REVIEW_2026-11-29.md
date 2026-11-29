# Phase 116 — CI Runner Diagnostic and Phase 115 Source Review

Date: 2026-11-29
Branch: `integration/dang-backend-safe-consolidation-2026-11-29`
Status: source review and two small source/test corrections completed; CI execution infrastructure did not start jobs; no test-passed claim.

## 1. CI failure diagnosis

The latest workflow runs after the Phase 115 source corrections were:
- DANG Python CI: run `46289661472`
- Python Quality: run `46289661459`
- Google Play RTDN Ordering SQL: run `46289661490`

For DANG Python CI and Python Quality, the GitHub Actions jobs endpoint reported:
- `runner_id: 0` for every job;
- `steps: []` for every job;
- jobs were created and marked failed within approximately one to two seconds;
- no runner name or logs URL was supplied.

The GitHub job-log endpoint returned `BlobNotFound`. The workflow-job-steps endpoint supplied no step records. The same runner_id=0 / empty-steps behavior was observed on the prior attempts, including runs `46289397132` and `46289397174`.

### Conclusion

These workflow records do **not** show pytest, Ruff, PostgreSQL, or the canonical baseline script executing and failing. They show that GitHub Actions jobs failed before a runner was assigned. The source code therefore cannot be blamed based on these run records, and no tests can be claimed as passed.

The separate Google Play RTDN workflow also failed before any runner/step evidence was available; it is unrelated to the Phase 115 provider usage code.

The precise account/repository reason for runner allocation failure is not exposed by the available job metadata. It may require checking repository Actions settings, account billing/usage limits, runner availability, or GitHub service status. No settings were changed.

## 2. Source review findings and corrections

### Provider usage contract

File: `apps/api/src/dang/providers/contracts.py`

- Moved `ProviderUsageContext` before `GenerationRequest` so the type is defined before it is referenced.
- Corrected the indentation of the verified-receipt validation error.
- No contract behavior or billing behavior was broadened.

Fetch-back blob after correction: `75e7dc5f4143cfe0d5d02e3e03ebb476cf34a1a2`.

### Provider router regression test

File: `tests/test_llm_providers.py`

- Replaced an over-escaped planner response fixture with `json.dumps({"goal": "ok"})`, ensuring the mocked provider content is valid JSON.
- The test still asserts that tenant/user/request/call identifiers do not appear in the outbound Gemini request body and that the returned usage event contains the trusted context.

Fetch-back blob after correction: `73db61e7b448b959a4455d1553753ab11353fadf`.

### Other reviewed paths

- `ModelRouter` discards adapter-supplied usage events and creates its own event using the trusted request context.
- Planner and Responder pass context via typed internal request fields, not prompt messages.
- AgentCore creates distinct planning/final-response call IDs and collects events per request.
- Existing API response assembly does not serialize the internal usage event field.
- Bearer tokens are not copied into usage context/events.

## 3. What remains unverified

Because no GitHub runner was assigned:
- pytest has not been executed for these changes;
- Ruff has not been executed for these changes;
- no local test result is available in this session;
- no live Gemini call was made.

The canonical migration baseline remains an independent known blocker from prior phases. No attempt was made to synthesize or apply missing historical migrations.

## 4. Gate decision

**Phase 115 source implementation remains unverified. Phase 116 does not pass the test gate.**

Do not proceed to durable usage persistence, automatic billing, or charging until:
1. GitHub Actions runner allocation is restored or a trusted local runner is used;
2. targeted provider/AgentCore tests pass;
3. Ruff and the full Python suite pass;
4. canonical migration history is recovered from an authoritative source before any new durable schema work.

## 5. Change boundary

No GitHub Actions settings, repository permissions, branch protection, runner configuration, billing settings, Supabase database, migration, n8n workflow, Cloudflare Worker, Neon project, pricing catalog, secret, production deployment, PR merge, or default branch was changed. No provider call or customer charge was made.
