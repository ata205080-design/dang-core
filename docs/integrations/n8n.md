# n8n Tool Execution Gateway

## Responsibility boundary

DANG Core remains the authority for tenant identity, membership, RBAC, tool registry, risk classification, approval decisions, idempotency and audit persistence. n8n only invokes the registered child workflow and returns its execution evidence.

The dedicated workflow is **DANG — Tool Execution Gateway** in the DANG n8n project. Its webhook path is `POST /webhook/dang-tool-execute`. It is created as an unpublished draft; do not activate it until the deployment gate is approved.

## Authentication

The webhook uses n8n Header Auth with the existing `X-DANG-Gateway-Key` credential. The Core adapter sends that header over HTTPS. The configured secret must be at least 32 characters and must match the credential configured on the n8n webhook. Never put it in browser code or commit a real value.

This integration does not claim HMAC verification. Authentication is provided by the TLS-protected Header Auth credential; idempotency and replay handling remain enforced by the Core's durable execution persistence.

## Request contract

The dispatcher sends contract version `1.0` with:

- `request_id` and `trace_id`
- server-resolved `organization_id` and actor `user_id` / `role`
- registered `tool_id`, `version` and `workflow_id`
- schema-validated `input`
- `execution.idempotency_key` and optional `approval_id`

The gateway validates identifiers and input shape before invoking the registered workflow ID. Each child workflow must have an **Execute Workflow Trigger** configured to accept all data. The child workflow must be published/available to n8n's Execute Sub-workflow node before it can be invoked. Child workflows should not expose public webhooks unless separately required.

## Response contract

The gateway returns exactly one of:

- `accepted`: the child workflow ran, but did not return verifiable terminal evidence
- `succeeded`: the child explicitly returned `status: "succeeded"` and a result object
- `failed`: the child explicitly returned `status: "failed"` with a stable `error_code`

An HTTP 2xx response alone is not business-operation success. Missing or ambiguous child evidence is never promoted to success.

## Deployment gate

1. Configure the n8n Header Auth credential with the same server-side secret as `DANG_N8N_SHARED_SECRET`.
2. Publish the registered child workflows required by the tenant tool registry; keep the gateway unpublished until its own gate passes.
3. Configure `DANG_N8N_WEBHOOK_URL` to the gateway production URL only after the gateway is published.
4. Confirm each registered child workflow ID exists, is available to the n8n project, and accepts the DANG execution payload.
5. Test with a disposable tenant and a read-only child workflow.
6. Verify the persisted execution result and audit evidence in the Core.
7. Only then enable the Core runtime and publish the gateway workflow.

No production workflow is activated by this integration change.
