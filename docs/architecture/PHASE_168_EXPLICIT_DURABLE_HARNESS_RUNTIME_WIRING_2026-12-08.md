# Phase 168 — Explicit Durable Harness Runtime Wiring

Date: 2026-12-08
Branch: `feat/dang-durable-runtime-wiring`
Base: `feat/agent-harness-completion`
Status: IMPLEMENTED; CI verification pending; feature remains disabled by default.

## Purpose

Connect the already-tested durable AgentCore lifecycle components to the production runtime factory without silently changing existing deployments.

## Changes

- Add the opt-in `DANG_DURABLE_HARNESS_ENABLED` runtime gate (default false).
- When enabled, construct and inject the run coordinator, checkpoint store, step journal, resume coordinator, and recovery handler as one complete dependency set.
- Configure a bounded worker identity and lease duration (`DANG_DURABLE_HARNESS_WORKER_ID`, `DANG_DURABLE_HARNESS_LEASE_SECONDS`).
- Keep the existing in-memory AgentCore lifecycle unchanged when the flag is false.
- Use a fail-closed external execution observer that reports unknown state. It cannot certify success or authorize replay; unresolved external outcomes are quarantined for manual review until provider-specific evidence adapters exist.
- Add factory tests for default-off behavior, complete dependency injection, and invalid worker/lease settings.

## Safety

- No live Supabase migration, deployment, secret change, worker/scheduler activation, or merge is performed.
- The feature gate must remain false until the live DANG project is verified to contain the required run RPCs and RLS/lease-fencing contracts.
- Enabling the gate does not imply production readiness. External execution recovery remains manual-review-only without verifiable provider evidence.

## Verification required

Run the Python Quality and Squid Egress Proxy Runtime workflows on this branch, then exercise the durable lifecycle against a disposable PostgreSQL/Supabase-compatible environment. Live production enablement remains a separate approval gate.
