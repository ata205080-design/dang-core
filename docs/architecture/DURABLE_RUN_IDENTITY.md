# Durable Run Identity Contract

## Identity

A durable run is identified by the tuple:

- `organization_id`
- `actor_id`
- `request_id`

The database enforces one run per `(organization_id, request_id)`. Replays must return the same run only when the actor and immutable request fingerprint also match. Reusing a request ID with a different actor or execution input is a conflict, not a retry.

## Fingerprint version 2

The server computes a canonical SHA-256 fingerprint over:

- User request text
- Response language
- Data classification
- Retrieved knowledge context supplied to planning
- Conversation context supplied to planning

The stored value is `sha256:v2:<64 lowercase hex characters>`. Raw prompts and context are not stored in the identity column. The digest is an idempotency comparison value, not encryption or anonymization; low-entropy input can still be guessed offline, so access to run metadata remains restricted.

The persistence adapter continues to accept the previous `sha256:v1:` representation for compatibility with any already-created records. New fingerprints are emitted as v2. The additive SQL migration accepts both versions so old records remain readable while new requests bind all known planning context.

## Trust boundary

The RPC is executable only by `service_role`; `anon` and `authenticated` cannot call it. The SECURITY DEFINER function still checks that the supplied actor is an active member of the supplied organization. The actor ID must originate from verified server-side identity context and must never be accepted from model output or an untrusted request body.

## Lifecycle building blocks implemented

The backend now includes these separately testable building blocks:

- Atomic actor-bound create-or-replay with immutable request fingerprint.
- Fenced run lease claim, renewal, and release RPCs.
- Fenced run-step persistence and append-only Harness checkpoint snapshots.
- A terminal completion RPC that locks the run, verifies the current worker/token/expiry, writes `succeeded` or `failed`, and expires the lease in the same transaction.
- Python persistence and coordinator methods for lease renewal, explicit lease relinquishment for suspension, checkpoint-before-release suspension orchestration, and terminal completion. The coordinator validates the checkpoint tenant/run/actor/request identity and waiting state, saves it under the active fencing token, then releases the lease. A failed checkpoint write prevents release.
- Terminal completion now aligns with the canonical `agent_runs.status` values: Harness `COMPLETED` → `succeeded`, `FAILED` → `failed`, `REJECTED` → `blocked`, `CANCELLED` → `cancelled`, and `UNKNOWN_OUTCOME` → `blocked`. Every non-success terminal status requires a non-empty error code; unknown external outcomes are never represented as success.

The terminal completion SQL contract has a disposable-database test for successful completion, failed completion, stale-token rejection, duplicate terminal completion, null/unsupported status rejection, and atomic lease expiry. Python contract tests cover RPC payloads, validation, lease renewal, and completion coordination. These tests are committed but have not yet been observed running because the current GitHub Actions jobs fail before their first step.

## Lifecycle integration gate

Creating a durable identity is not equivalent to executing a durable run. Before AgentCore uses this store, the runtime must:

1. Create or replay the actor-bound run.
2. Acquire a valid lease and fencing token.
3. Use the database run UUID, never the HTTP request UUID, as the Harness run ID.
4. Persist checkpoints and step transitions under the active fencing token.
5. Persist the terminal state or complete waiting checkpoint/metadata under the same lease contract. Map Harness terminal states only through the reviewed canonical status mapping; non-success outcomes require an error code.
6. For nonterminal suspension, use the coordinator suspension path: validate tenant/run/actor/request identity and waiting state, commit the checkpoint under the active fencing token, then release the exact lease; a checkpoint or release failure must fail closed.
7. Restore only tenant-scoped, version-valid checkpoints and avoid replaying completed external side effects.

Until those lifecycle operations are wired and tested end-to-end, the durable run identity feature remains infrastructure-only and is not advertised as production execution recovery.
