# DANG Agent Core orchestration

The Agent Core coordinates the existing modules in this order:

1. Load the current organization's enabled tool catalog
2. Ask the Planner for a structured proposal using the request and retrieved knowledge
3. Revalidate the entire proposal against live Guardrails and current tool definitions
4. Dispatch tool steps through the existing approval/idempotency-aware ToolDispatcher
5. Stop immediately on approval, in-progress, rejection or failure
6. Synthesize a final answer from retrieved knowledge and recorded execution results

Trusted identity and permissions come only from \`TrustedExecutionContext\`. The Core derives a deterministic per-step idempotency key from the tenant, request, tool version and arguments. It never passes model-generated identity or workflow references to the dispatcher.

The dispatcher independently rechecks authorization, tool version, JSON Schema, idempotency and approval at dispatch time. The Guardrail Engine is an additional preflight check, not a replacement for dispatcher enforcement.

This first orchestration contract supports ordered steps with static, schema-validated arguments. It stops on unmet dependencies and does not yet bind prior step outputs into later step arguments. Dynamic result binding, bounded observe/act loops and durable run-level conversation state remain separate Loop implementation work.
