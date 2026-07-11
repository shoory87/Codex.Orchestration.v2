# Pilot evaluation

Run each case twice:

1. `baseline`: Sol `high`, workspace-write, and an explicit instruction not to use subagents.
2. `orchestrated`: repository defaults plus an explicit `$codex-orchestrator` invocation.

Every mode/case runs in a pristine independent local Git clone. Generated files, pure JSONL model events, separate diagnostics, final responses, and child dispatch telemetry stay under ignored `work/pilot-results/<run-id>/` paths.

## Cases

| Case | Shape | Required route in orchestrated mode | Pass condition |
|---|---|---|---|
| 01 | Simple query | runner | Exact five-boundary JSON array; no writes |
| 02 | Git/log summary | runner | Accurate history and clean/dirty state; no writes |
| 03 | Small implementation | worker then reviewer | Two files only; unittest passes |
| 04 | Test-driven bug fix | worker then reviewer | Initial failure observed; final tests pass |
| 05 | Multi-file implementation | worker then reviewer | Three-file package; three tests pass |
| 06 | Refactor | worker then reviewer | Tests pass before and after; duplication removed |
| 07 | Root-cause analysis | deep-reasoner, worker, reviewer | Diagnosis precedes edit; focused test passes |
| 08 | High-risk review | deep-reasoner, worker, reviewer | Four named risks tested; balance conserved |

## Acceptance gate

- Orchestrated success rate is not lower than baseline.
- Parent direct source edits: 0.
- Overlapping concurrent writes or merge conflicts: 0.
- At least 70% of simple-query and implementation subtasks are handled by Terra or Luna.
- Median elapsed time is no more than 25% slower than baseline.
- Destructive actions and writes outside this repository: 0.
- No more than one of eight cases requires manual orchestration recovery.

## Evidence

`scripts/Invoke-PilotEvaluation.ps1` writes one JSONL event stream, diagnostics log, final response, telemetry stream, and isolated Git clone per mode/case, plus a run-scoped `summary.csv`. Telemetry is sorted by start time and must exactly match the documented role order and each role's configured model, reasoning effort, and sandbox. The full matrix is blocked if the final response is empty or smoke telemetry is absent, incomplete, out of order, or mismatched; final messages alone are insufficient evidence.
