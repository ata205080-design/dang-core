# Bounded observe/act loop and step bindings

The Planner may create a dependent step by declaring:

- A prior tool step in \`depends_on\`
- An RFC 6901 JSON Pointer into the prior step's result
- A JSON Pointer target to an existing argument field

The Agent Core waits for the source step to complete with \`succeeded\`, resolves the source pointer, copies the value into a deep copy of the dependent arguments, and only then creates the next execution request. The dispatcher revalidates the fully resolved arguments against the live tool schema. Missing results or pointers stop the run; no placeholder value is dispatched.

Binding sources must be earlier tool steps and explicit dependencies. Response steps cannot have bindings. Duplicate step IDs and invalid JSON Pointer escapes are rejected. The idempotency key is derived from resolved arguments, so a different resolved action cannot reuse the previous step's idempotency identity.

This is a bounded sequential execution loop: it stops on approval, in-progress, rejection, failure, or unresolved dependencies. It does not yet autonomously replan after observations or retry business actions; those behaviors require explicit retry budgets and effect verification.
