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

## Windows Python prerequisite for a live pilot

The evaluator chooses Python itself; it does **not** trust `python` or `py` found through `PATH`, and there is no command-line executable override. It accepts only an absolute, physical `python.exe` outside the workspace and controller directory when Windows Authenticode reports a valid signature whose signer simple name is exactly `Python Software Foundation`.

If no such Python installation is available, the evaluator fails **before dispatch** and starts no Codex role. Install an official, signed Windows Python distribution from the Python Software Foundation, then retry the same pilot procedure with a new `RunId`. This check is for the contributor-only Windows evaluator; it does not change normal plugin installation or a project's role-model settings.

On a Windows host without symbolic-link creation privilege, local tests that require a file symbolic link are skipped. A directory junction is a different reparse-point mechanism, so its result does not prove file-symlink coverage. The external-PATH executable checks establish only a safe location, not cryptographic identity: trust the host administrator and its `codex` executable. TOCTOU races and same-privilege host compromise remain outside this public-beta threat model.

If a gate fails **before dispatch**, it writes a failure `acceptance.json` below `work/pilot-preflight-results/<RunId>/` and starts no Codex process. This is expected, for example, when a full run has no valid smoke artifact.

## Required order

Use a clean source worktree. First run the six-row smoke matrix (cases 01, 03, and 07 in both modes):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
  -Mode all -Cases 1,3,7 -Gate smoke -RunId smoke-20260713
```

Open `work\pilot-results\smoke-20260713\acceptance.json`. Continue only when its top-level `status` is `passed` and the process exit code is `0`.

Then run the sixteen-row full matrix. Pass only the controller-owned smoke `RunId`; the evaluator derives and safely reads that run's `acceptance.json`, `summary.csv`, and telemetry below `work\pilot-results`. The smoke artifact must be a passed, post-dispatch, six-row smoke artifact from the **same commit**:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
  -Mode all -Gate full -RunId full-20260713 `
  -SmokeRunId smoke-20260713
```

`-Gate none` is only for focused deterministic tests or an experimental performance screen. It is not a release result and is not acceptance evidence. Do not use it to claim a public-beta live smoke or full result.

## Experimental P2 staged evaluation (contributors only)

Use this procedure only when measuring the source-controlled experimental P2 profile. It is separate from the `default` profile and does not change public plugin defaults or make P2 a release candidate. Use new, descriptive run identifiers and keep the source worktree clean.

### Required P2 preflight (before the four probes)

Run this once from the exact committed and pushed source revision that you intend to measure. Do not edit the source, switch commits, change the selected profile, or change Codex configuration after these checks. If any command below fails, or either Git command prints output, stop before dispatching a role and fix that condition first.

First, open a **new** PowerShell process without your profile, then use that same window for the remaining preflight commands and all four probes:

```powershell
powershell -NoProfile
```

In the new window, remove only the three inherited Codex thread variables from that window's in-memory environment:

```powershell
$p2InheritedThreadVariables = @(
  'CODEX_INTERNAL_ORIGINATOR_OVERRIDE',
  'CODEX_THREAD_ID',
  'CODEX_PERMISSION_PROFILE'
)
foreach ($p2Variable in $p2InheritedThreadVariables) {
  Remove-Item -LiteralPath "Env:$p2Variable" -ErrorAction SilentlyContinue
}
```

This prevents a previous parent Codex thread from being reused accidentally. It does **not** edit user, machine, repository, plugin, model, sandbox, or permission settings; closing this PowerShell window also discards the change.

Confirm that the measured revision is clean and has no whitespace errors:

```powershell
git status --porcelain
git diff --check
```

Both commands must complete successfully, and `git status --porcelain` must print nothing. Next, verify the exact P2 static contract and run the current deterministic Windows suite. The suite is intentionally comprehensive and can take several minutes; allow it to finish rather than treating a timeout as a pass.

```powershell
python scripts\validate_orchestration.py --root . --scope all --role-profile p2-worker-luna-reviewer-medium
python -m unittest discover -s tests -v
```

Record the installed Codex CLI version and the SHA-256 hashes of the exact role contracts and controller inputs being measured:

```powershell
codex --version

$p2MeasuredFiles = @(
  '.codex\agents\deep-reasoner.toml',
  '.codex\agents\worker.toml',
  '.codex\agents\runner.toml',
  '.codex\agents\reviewer.toml',
  'references\pilot-role-profiles.toml',
  'scripts\PilotEvaluation.Profiles.ps1',
  'scripts\Invoke-PilotEvaluation.ps1',
  'scripts\Invoke-CodexOrchestration.ps1'
)
Get-FileHash -Algorithm SHA256 -LiteralPath $p2MeasuredFiles |
  Sort-Object Path |
  Format-Table Algorithm, Hash, Path -AutoSize
```

Save this command output with the planned P2 evidence. It identifies the exact input set behind every probe, smoke, and full result. These checks do not accept a profile file path, raw model value, custom permission, or arbitrary artifact path; P2 is still selected only by its fixed name.

Before the official smoke, run a small P2 **performance screen**. Commit the evaluator you intend to measure, confirm that `git status --short` has no output, and do not change that commit or the selected P2 profile during the four probes, smoke, and full run. Each probe below is a paired case-03 measurement: its one `summary.csv` contains both the baseline and the P2 orchestrated row. Use four fresh, uniquely named `RunId` values:

```powershell
$p2ProbeRunIds = @(
  'p2-case03-probe-1-20260713',
  'p2-case03-probe-2-20260713',
  'p2-case03-probe-3-20260713',
  'p2-case03-probe-4-20260713'
)

foreach ($p2ProbeRunId in $p2ProbeRunIds) {
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
    -Mode all -Cases 3 -Gate none `
    -RoleProfile p2-worker-luna-reviewer-medium `
    -RunId $p2ProbeRunId
}
```

After **each** probe, immediately stop and diagnose; do **not** start another probe, smoke, or full run if any row is invalid or fails, `recovery_count` is greater than `0`, `git status --short` has output, clone or manifest validation fails or is unsafe, or the selected P2 profile name, SHA-256, or complete role tuples are absent or do not match. Preserve that probe's evidence. After correcting the cause, use a **new** `RunId`.

For each probe, open `work\pilot-results\<RunId>\summary.csv`, take the case-03 `elapsed_seconds` values for `baseline` and `orchestrated`, and calculate one paired overhead: `(orchestrated / baseline - 1) * 100`. This produces four percentages. Do **not** average raw seconds and do **not** pool an r4 run, a `default` profile run, or a different commit/profile with these four P2 pairs.

- **Green screen:** the median of the four overheads is `<= 25%` **and** at least three of the four individual pairs are `<= 25%`.
- **Red screen:** the median is `> 25%` **and** at least three pairs fail the `25%` limit. Stop: this is a P2 performance **NO-GO**. Do not run smoke or full, and do not create a tag or release.
- **Unstable screen:** every other result. It is neither a speed pass nor a release result. The plan may still allow proceeding to the official P2 smoke to collect its acceptance evidence, but it does not make P2 eligible for a tag or release.

`-Gate none` is only the focused screen; it is not acceptance evidence. After the screen, run the official P2 smoke with the same clean commit and named P2 profile:

```powershell
$p2SmokeRunId = 'p2-smoke-20260713'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
  -Mode all -Cases 1,3,7 -Gate smoke `
  -RoleProfile p2-worker-luna-reviewer-medium `
  -RunId $p2SmokeRunId
```

Continue only if that command exits with `0` and `work\pilot-results\$p2SmokeRunId\acceptance.json` has top-level `status` set to `passed`. Then run P2 full with the **same P2 smoke run identifier**:

```powershell
$p2FullRunId = 'p2-full-20260713'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 `
  -Mode all -Gate full `
  -RoleProfile p2-worker-luna-reviewer-medium `
  -RunId $p2FullRunId `
  -SmokeRunId $p2SmokeRunId
```

Do not mix `default` and P2 evidence: a full P2 run requires a passed P2 smoke from the same commit and profile, with that exact P2 smoke `RunId` supplied as `-SmokeRunId`; a default full run requires default smoke evidence. The evaluator accepts only the controller-owned `-SmokeRunId`; it does not accept an arbitrary artifact path. P2 remains experimental and unmeasured until this staged evaluation produces live evidence; even a passing result does not by itself create a release.

## What `acceptance.json` proves

`acceptance.json` is versioned evidence, not a summary message. It records the gate, stage, source commit, exact matrix, source-cleanliness snapshots, summary CSV path and SHA-256, smoke prerequisite, metric numerators/denominators/thresholds, and errors.

For a smoke or full result to pass, all of these must pass:

- complete unique rows, with each row's success calculated from exit code `0` plus valid event, final, telemetry, and case checks;
- `orchestrated success rate >= baseline success rate`;
- `100 × (orchestrated median / baseline median - 1) <= 25`;
- `100 × Terra-or-Luna dispatches / all orchestrated dispatches >= 70`;
- for every evaluated matrix, including the six-row smoke and sixteen-row full matrix: no more than one recovery for any route and no more than one recovery across all orchestrated rows;
- clean source before and after, plus observable clone and generated-manifest safety evidence;
- for `-Gate full`, a valid passed controller-owned smoke `RunId` for this exact commit and profile; caller-supplied smoke paths are rejected.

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

The latest live r4 smoke completed all six functional rows, but did not pass the aggregate release contract: the orchestrated median was **+107.728857%** (about **108% slower**) than baseline, above the 25% limit. P2 has not yet been live measured. The worker write-sandbox host behavior and real macOS/Linux Codex installations also still require live confirmation.

Therefore this branch must not receive the `v0.1.0-beta.1` tag or a release until a new clean smoke and same-commit full run both produce `status: "passed"`. A failure is useful evidence: retain its artifacts, fix the cause, use a new `RunId`, and repeat the required order. The evaluator never changes global Codex configuration; rollback removes repository-scoped evaluator, skill, configuration, and generated work files only.
