# Phase 174 — Just-in-time Outbox Claiming

Date: 2026-12-01

## Problem

The worker previously claimed a batch of outbox deliveries and then processed the batch sequentially. Every event's delivery lease started at claim time, so later events could wait behind long-running handlers and expire before their execution began. That could cause unnecessary reclaims, consume delivery attempts, and eventually dead-letter work that had not started.

## Change

- `run_once(limit=N)` now claims one event at a time, immediately before processing it.
- Each claim still uses the configured operation/outbox lease duration.
- The worker continues until it processes up to the requested limit or the outbox has no currently claimable event.
- The adapter and SQL contracts remain unchanged; the scheduling behavior is isolated to the worker.
- Added a regression assertion that the worker requests a single-event claim for each claim attempt.

## Validation

The updated worker and regression test were read back from the active GitHub branch. GitHub Actions has not produced an executable test run; no pytest, Ruff, PostgreSQL, or Squid pass is claimed.

## Safety

No database migration or production setting was changed for this phase. PR #7 remains Draft and unmerged.
