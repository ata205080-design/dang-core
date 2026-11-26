# n8n Integration Contract

## Role

n8n executes explicitly registered workflows. It must not decide user identity, tenant membership, role permissions, or approval validity.

## Request

The DANG Core adapter sends a JSON payload containing:

- contract version
- request and trace identifiers
- server-resolved organization identifier
- server-resolved actor identifier and role
- registered tool identifier, version, and workflow identifier
- schema-validated input
- idempotency key and approval reference

The receiver must verify the request signature, timestamp tolerance, and replay protection before processing. The receiver must independently reject unknown workflow identifiers.

## Response

A synchronous response must use one of these statuses:

- accepted: execution was accepted but has not completed
- succeeded: execution completed and includes a result object
- failed: execution failed and includes a stable error code

HTTP 2xx alone does not prove business-operation success.

## Deployment Gate

Do not connect this adapter to the current deployed Worker or activate n8n workflows until the authentication contract is aligned. The existing Worker currently uses a gateway-key header and a test webhook path; this adapter currently uses timestamped HMAC headers. They are intentionally not treated as compatible.
