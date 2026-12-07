# Recovery Worker

The recovery worker reconciles durable Agent runs after interrupted execution. It does not assume a particular external automation product.

## Processing flow

1. Discover eligible runs within the tenant scope.
2. Claim a fenced lease and validate the worker identity.
3. Inspect persisted run steps and their idempotency references.
4. For an external step, use an injected provider-neutral `ExecutionObserver` with its `execution_target_ref` and `external_execution_id`.
5. Verify the business effect using trusted evidence; provider status alone is not proof of success.
6. Persist the outcome only while the current lease token and generation remain valid.

The worker must never release or overwrite work owned by a newer lease holder. Candidate discovery, observer implementation, and business-effect verification are injected dependencies. No scheduler is activated by importing the recovery module.
