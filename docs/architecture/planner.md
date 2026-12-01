# Planner safety contract

The Planner receives the user's request, language, data classification, role-scoped tool definitions and registered JSON input schemas. It produces an ordered proposal only; it has no executor, credentials, tenant identifiers, workflow identifiers, or approval authority.

Every proposed tool ID must exist in the supplied organization/role-scoped catalog. Every argument object is validated against the exact registered JSON Schema with unknown properties rejected by that schema. Risk and approval requirements are inherited from the registered tool definition, never trusted from model output. High and critical risk steps always require approval even if a catalog record is misconfigured.

Dependencies must refer only to earlier steps. Step IDs are unique. A response-only step must have no tool ID or arguments and can only be final. The Planner rejects malformed JSON, schema violations, unavailable tools, and invalid dependency graphs before a plan is returned.

A returned plan is not permission to execute. The Guardrails and Executor must independently authorize each action against trusted authenticated context and current tool definitions immediately before dispatch.
