# Phase 66 — n8n Result Evidence Shape Validation

Date: 2026-11-29

## Finding

The read-only n8n observer previously considered any non-empty `data.resultData.runData` dictionary to be available result evidence. A malformed payload such as a node name mapped to a string, an empty run entry, or a run entry with an empty `data` object could therefore produce an evidence reference.

The recovery handler still requires an independent business-effect verifier, but malformed execution payloads should not even be promoted to the evidence-verification stage.

## Change

Updated `N8nExecutionObserver.get_execution_state` to issue an evidence reference only when:
- `runData` is an object;
- at least one node value is a non-empty list;
- at least one run entry is an object; and
- that run entry contains a non-empty `data` object.

A successful n8n status without this structured evidence remains a manual-review condition in the recovery coordinator. The observer remains read-only and continues to validate the exact execution ID and workflow ID.

## Regression coverage

Updated the positive observer fixture to contain a structured node output and added negative cases for:
- non-list node run data;
- empty run entries;
- empty run data objects;
- empty `runData`.

The observer and its tests were added to the CI Ruff scope.

## Safety and verification

- Source/test/workflow/document writes were fetched back from the safe integration branch.
- No n8n API call was made against the user's live instance.
- No workflow, credential, schedule, Supabase row, migration, Cloudflare/Neon setting, payment setting, or production resource was changed.
- Tests and Ruff have not executed; current GitHub Actions jobs have `runner_id=0` and zero steps.
- This phase is source-updated but **not verified/frozen**.
