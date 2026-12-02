# Phase 205 — Conversation Receipt Integrity Fix

Date: 2026-12-01  
Implementation branch: `feature/backend-architecture-alignment`  
Scope: source-only remediation of the receipt-table integrity weakness found in Phase 204.

## 1. Change delivered

Added migration:

`supabase/migrations/20261201090000_dang_conversation_receipt_integrity.sql`

The migration:

- Adds unique identity keys for conversations and messages.
- Adds composite foreign keys binding conversation receipts to the exact organization/user/conversation tuple.
- Adds a composite foreign key binding each message receipt to the exact conversation/message/user tuple.
- Adds supporting indexes for referential checks and cascade paths.
- Revokes direct authenticated INSERT privileges on `agent_conversation_receipts` and `agent_message_receipts`.
- Replaces the two receipt-writing RPCs with SECURITY DEFINER functions using an empty search_path, explicit authenticated identity and organization membership checks, and fully qualified table/helper references.
- Preserves the existing request-ID replay/conflict behavior.

The new SQL contract test attempts direct authenticated receipt inserts and a service-role insertion with a message belonging to another user/conversation. The former must fail on privileges; the latter must fail the composite foreign key.

## 2. Validation

Python Quality #3928 completed successfully on the receipt-integrity migration and updated SQL test. Durable Run PostgreSQL Contract #260 and Squid Egress Proxy Runtime #1388 also completed successfully on that commit.

A later full-chain validation exposed a test-harness issue in the subsequent assistant-write work: the disposable conversation fixture had no active organization_members row, and a service-role test attempted a direct SELECT not granted by the fixture. Those were corrected in the follow-up phase. The final validation is recorded in Phase 206.

## 3. Boundaries

- This migration is source-only and was applied only to disposable PostgreSQL CI.
- No canonical Supabase query or mutation was performed.
- No production migration, deployment, Render, Redis, or secret change was performed.
- The seven missing authoritative baseline SQL files remain a release blocker.

## 4. Outcome

- Receipt relationship integrity: **implemented**.
- Direct authenticated receipt INSERT: **revoked**.
- SQL regression coverage: **added**.
- Final integrated validation: **recorded in Phase 206**.
