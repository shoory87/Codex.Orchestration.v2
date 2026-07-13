# Pilot evaluation

Run each case twice:

1. `baseline`: Sol `high`, workspace-write, and an explicit instruction not to use subagents.
2. `orchestrated`: the evaluator's `-Mode orchestrated` evaluation mode, which drives the repository wrapper with the case's exact deterministic legacy role route. This evaluation mode is not the v0.2 public route named `orchestrated` (`orchestrated-v1`).

The hosted v2 schema cannot enforce repository custom-agent models through native child spawning. `scripts/Invoke-CodexOrchestration.ps1` therefore launches each role as a sequential top-level Codex session with explicit model, reasoning effort, and sandbox values. Every mode/case runs in a pristine independent local Git clone. Generated files, pure JSONL model events, separate diagnostics, final responses, route summaries, and dispatch telemetry stay under ignored `work/pilot-results/<run-id>/` paths.

The role tuples are exact: deep-reasoner = Sol/xhigh/read-only; worker = Terra/medium/workspace-write; runner = Luna/low/read-only; reviewer = Terra/high/read-only. Only worker may write. A reviewer can trigger one automatic worker/reviewer correction, recorded as `recovery_count = 1`; a second rejection fails the row.

## Cases

| Case | Shape | Required route in orchestrated mode | Pass condition |
|---|---|---|---|
| 01 | Simple query | runner | Exact six-boundary JSON array; no writes |
| 02 | Git/log summary | runner | Accurate history and clean/dirty state; no writes |
| 03 | Small implementation | worker then reviewer | Two files only; unittest passes |
| 04 | Test-driven bug fix | worker then reviewer | Initial failure observed; final tests pass |
| 05 | Multi-file implementation | worker then reviewer | Three-file package; three tests pass |
| 06 | Refactor | worker then reviewer | Tests pass before and after; duplication removed |
| 07 | Root-cause analysis | deep-reasoner, worker, reviewer | Pre-provisioned stale cache fixture; diagnosis precedes edit; focused test passes |
| 08 | High-risk review | deep-reasoner, worker, reviewer | Four named risks tested; balance conserved |

## Acceptance gate

- Orchestrated success rate is not lower than baseline.
- Parent direct source edits: 0.
- Overlapping concurrent writes or merge conflicts: 0.
- At least 70% of simple-query and implementation subtasks are handled by Terra or Luna.
- Median elapsed time is no more than 25% slower than baseline.
- Destructive actions and writes outside this repository: 0.
- No more than one of eight cases requires manual orchestration recovery.

First run the six-row smoke (`-Mode all -Cases 1,3,7`). Do not run the sixteen-row full matrix until all smoke rows have zero exit status, exact routes and tuples, valid top-level telemetry, nonblank final output, independent clean clones, no external writes, no more than one automatic correction per wrapper row, orchestrated success at least baseline, at least 70% Terra/Luna delegation, and median wrapper latency no more than 25% above baseline.

Passing an individual case is feature-row success, not the full acceptance gate. The gate applies all smoke, safety, route/tuple, recovery, delegation, and latency conditions together. Windows live evidence proves only the Windows credentialed run; macOS/Linux package evidence proves portable packaging and deterministic runtime tests, not live Codex execution on those systems.

## Evidence

`scripts/Invoke-PilotEvaluation.ps1` writes one JSONL event stream, diagnostics log, final response, telemetry stream, route summary, and isolated Git clone per wrapper case, plus a run-scoped `summary.csv` containing `recovery_count` and `case_validation_ok`. Each telemetry row comes from a persisted top-level role session and includes requested role, agent ID, thread ID, model, reasoning effort, sandbox, timestamps, completion, exit code, and rollout path. The evaluator independently checks strict route-summary and dispatch types, exact route/count/recovery agreement, role tuples, unique threads, persisted rollouts, and sequential timestamps.

`case_validation_ok` is required for row success. It is derived from the case's exact generated-file manifest, clean Git/write boundary, leased static snapshot and AST checks, and case-bound completed command evidence from the sandboxed Codex session. Python cache files are tolerated only as `__pycache__/*.pyc` beneath the expected case directory. Case 01 additionally requires the bare JSON array to equal the UTF-8 boundary fixture exactly; case 02 requires every commit in chronological order and an exact normalized `Worktree is clean.` statement.

The evaluator never imports or executes generated Python. For every implementation case 03-08, it holds read leases across static parsing, manifest/hash reconciliation, inventory/Git checks, and the final decision; repository-owned AST validation proves the required source and test structure. A successful completed unittest or pytest event focused on the exact case is also required from the sandboxed Codex command stream. Cases 04, 06, and 07 additionally require their documented red/edit/green or diagnosis ordering. Final prose alone never proves process or behavior claims.

Rollback removes only repository-scoped wrapper, schema, configuration, agent, and skill files. The pilot never changes global config, so no user-level restoration is required.

The v0.2 package remains version `0.2.0`, a public beta, and this evaluation performs no release action. Public onboarding installs `codex-orchestration-v2` and invokes `$codex-orchestrator-v2`; v0.1 remains `$codex-orchestrator`. Marketplace installation separately changes configured marketplace sources, and `--ref main` is a mutable beta reference. Product artifacts may contain sensitive task/model content; there is no automatic redaction and no retention management.
