# Phase 129 — Bounded OCR Process Output and Argument Validation

Date: 2026-11-29
Repository: ata205080-design/dang-core
Working branch: feature/operation-ledger-outbox

## Changes

- Tesseract image and PDF OCR now direct standard output to a temporary file instead of capturing the complete output in process memory.
- Each OCR adapter reads at most its configured output limit plus one byte, then rejects output that exceeds the limit.
- Standard error is discarded to avoid unbounded diagnostic output being accumulated in memory.
- Both image and PDF OCR language arguments now require an alphanumeric first character and a restricted language-code character set. Option-like values such as `--help` are rejected before invoking Tesseract.
- Scanned-PDF OCR now passes the remaining document deadline into each Tesseract invocation, so an individual page cannot consume the full per-process timeout when less document time remains.
- Regression tests were updated to exercise file-backed subprocess output, output-limit rejection, and option-like language rejection.

## Scope and limits

- This bounds OCR text output memory. Tesseract still runs with a per-invocation timeout and existing image pixel / PDF render limits.
- Temporary-file output is disk-backed; deployments must still provide adequate temporary storage and OS-level process/container resource limits.
- This does not claim that arbitrary untrusted image decoding or Tesseract execution is fully sandboxed. Production should run OCR in a restricted worker/container with CPU, memory, filesystem and process limits.
- No default upload size was increased.

## Verification

- Source and regression test changes were fetched back from the working branch.
- Tests and Ruff have not been run successfully. The latest observed GitHub Actions run for this branch head (run ID `46305069154`) ended in failure; job `141478427878` returned `steps: null` and no job log URL. The available evidence does not identify a code-level failure.
- No test-pass claim is made.

## Explicit non-actions

- No database or Supabase migration was changed or executed.
- No OCR service, worker, scheduler or production setting was activated.
- No secrets or external provider credentials were added.
- No merge, deployment or release was performed.
