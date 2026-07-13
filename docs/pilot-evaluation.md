# Pilot evaluation and release gate

This document describes the Windows pilot evaluator for contributors. It is not a required step for a normal plugin user. The source worktree must be clean before every live evaluation, and every `RunId` must be new.

Each requested case runs twice in a fresh local clone:

1. `baseline`: Sol `high`, `workspace-write`, with an explicit instruction not to use subagents.
2. `orchestrated`: the deterministic route with exact role tuples.

The fixed `default` orchestrated tuples are `deep-reasoner = Sol/xhigh/read-only`, `worker = Terra/medium/workspace-write`, `runner = Luna/low/read-only`, and `reviewer = Terra/high/read-only`. A reviewer may request one worker/reviewer correction. A second request fails the row.

## Pilot performance profiles are not public plugin settings

Pilot performance profiles are pilot-only, contributor-only, named, source-controlled measurement inputs. They are not files or raw model settings supplied by a caller. The experimental `p2-worker-luna-reviewer-medium` profile keeps `deep-reasoner = Sol/xhigh`, uses `worker = Luna/medium`, `runner = Luna/medium`, and `reviewer = Terra/medium`; the controller-owned sandbox policy and routes do not change.

P2 is experimental. It does not change the public plugin defaults, does not change a normal user's installed package, and has not passed the speed gate. A public package `.codex-orchestration.toml` or its `--role-config` option is not an acceptance-evaluation profile and cannot be used as one. It remains the separate, documented way for a project user to choose only known-role `model` and `reasoning_effort` values while the package preserves its fixed sandbox policy.

## Where evidence is written

The evaluator creates fresh, sibling roots below the repository:

- controller evidence: `work/pilot-results/<RunId>/`
- disposable cloned workspaces: `work/pilot-workspaces/<RunId>/`

The run directory contains `summary.csv`, `acceptance.json`, and one directory per mode/case. A case directory contains the event stream, diagnostics, final response, telemetry, route summary, and other validation evidence. The evaluator rejects reused directories and link/junction/reparse-point paths.

On a Windows host without symbolic-link creation privilege, local tests that require a file symbolic link are skipped. A directory junction is a different reparse-point mechanism, so its result does not prove file-symlink coverage. The external-PATH executable checks establish only a safe location, not cryptographic identity: trust the host administrator and its `codex` executable. TOCTOU races and same-privilege host compromise remain outside this public-beta threat model.

If a gate fails **before dispatch**, it writes a failure `acceptance.json` below `work/pilot-preflight-results/<RunId>/` and starts no Codex process. This is expected, for example, when a full run has no valid smoke artifact.

## Required order

Use a clean source worktree. First run the six-row smoke matrix (cases 01, 03, and 07 in both modes):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
  -Mode all -Cases 1,3,7 -Gate smoke -RunId smoke-20260713
```

Open `work\pilot-results\smoke-20260713\acceptance.json`. Continue only when its top-level `status` is `passed` and the process exit code is `0`.

Then run the sixteen-row full matrix. The smoke artifact must be a passed, post-dispatch, six-row smoke artifact from the **same commit**:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
  -Mode all -Gate full -RunId full-20260713 `
  -SmokeAcceptancePath work\pilot-results\smoke-20260713\acceptance.json
```

`-Gate none` is only for focused deterministic tests or an experimental performance screen. It is not a release result and is not acceptance evidence. Do not use it to claim a public-beta live smoke or full result.

## What `acceptance.json` proves

`acceptance.json` is versioned evidence, not a summary message. It records the gate, stage, source commit, exact matrix, source-cleanliness snapshots, summary CSV path and SHA-256, smoke prerequisite, metric numerators/denominators/thresholds, and errors.

For a smoke or full result to pass, all of these must pass:

- complete unique rows, with each row's success calculated from exit code `0` plus valid event, final, telemetry, and case checks;
- `orchestrated success rate >= baseline success rate`;
- `100 × (orchestrated median / baseline median - 1) <= 25`;
- `100 × Terra-or-Luna dispatches / all orchestrated dispatches >= 70`;
- for every evaluated matrix, including the six-row smoke and sixteen-row full matrix: no more than one recovery for any route and no more than one recovery across all orchestrated rows;
- clean source before and after, plus observable clone and generated-manifest safety evidence;
- for `-Gate full`, a valid passed smoke artifact for this exact commit.

The evaluator also independently checks exact role tuples, unique persisted session rollouts, chronological timestamps, nonblank final output, and case-specific static/process/command evidence. Final prose alone never proves a passing case.

## Cases

| Case | Shape | Orchestrated route |
|---|---|---|
| 01 | Simple query | runner |
| 02 | Git/log summary | runner |
| 03 | Small implementation | worker, reviewer |
| 04 | Test-driven bug fix | worker, reviewer |
| 05 | Multi-file implementation | worker, reviewer |
| 06 | Refactor | worker, reviewer |
| 07 | Root-cause analysis | deep-reasoner, worker, reviewer |
| 08 | High-risk review | deep-reasoner, worker, reviewer |

## Current release status: NO-GO

Earlier live rows provided useful per-row functionality evidence, but they did not pass the new aggregate release contract. In particular, the observed orchestrated median time was about 69% slower than baseline, above the 25% limit. The worker write-sandbox host behavior and real macOS/Linux Codex installations also still require live confirmation.

Therefore this branch must not receive the `v0.1.0-beta.1` tag or a release until a new clean smoke and same-commit full run both produce `status: "passed"`. A failure is useful evidence: retain its artifacts, fix the cause, use a new `RunId`, and repeat the required order. The evaluator never changes global Codex configuration; rollback removes repository-scoped evaluator, skill, configuration, and generated work files only.
