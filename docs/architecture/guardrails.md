# Plan authorization and execution guardrails

The Guardrail Engine is a separate, mandatory authorization pass between planning and execution. It uses only the trusted authenticated execution context created by the API, never identity or permission claims emitted by the model.

Before any tool step can be dispatched, the engine reloads the current tool definition from the active organization's registry and checks:

- The tool still exists and remains enabled
- The tool version, input schema and workflow reference have not changed since planning
- The current trusted role and explicit \`tool:<id>:execute\` permission allow the action
- The tool belongs to the active organization or is an approved global definition
- Arguments still satisfy the current registered JSON Schema
- High and critical risk actions require human approval

The decision is either \`allowed\` or \`approval_required\`. A denial raises \`GuardrailDenied\` and must stop execution. This check must run again immediately before each tool dispatch; an earlier plan approval is not a permanent authorization grant.
