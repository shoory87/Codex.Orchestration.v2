---
name: codex-orchestrator
description: Run a bounded, explicit public-beta Codex role route for repository investigation, implementation, or independent review. Use when the user asks to coordinate runner, worker, reviewer, or deep-reasoner roles with recorded per-role model, reasoning, and fixed sandbox settings.
---

# Codex Orchestrator

Activate this skill by writing `$codex-orchestrator` in a new Codex task. Use only an explicit route: `runner`, `worker,reviewer`, or `deep-reasoner,worker,reviewer`. The bundled Python `scripts/run_orchestration.py` is the canonical public runtime. Do not use native child-agent spawning for these routes.

## Before dispatch

1. State the task scope, requested files, required validation, and completion evidence.
2. Use a fresh output directory outside the target workspace. The controller must own it; do not reuse an old run directory.
3. Do not allow overlapping workers. Routes run sequentially, and a reviewer may request only one automatic worker/reviewer correction.

The fixed sandbox policy is exact: `worker` uses `workspace-write`; `deep-reasoner`, `runner`, and `reviewer` use `read-only`. The optional project `.codex-orchestration.toml` or explicit `--role-config` may set only `model` and `reasoning_effort` for known roles. Do not add `sandbox`: every sandbox override is rejected.

`allowed files` is a task and review boundary in v0.1, not a per-file operating-system permission. The worker can write in the target workspace, so use a test branch or copy for important work and inspect `git diff` before accepting the result.

## Run and inspect

Normal installed use does not need this command: start a Codex task and write `$codex-orchestrator`. The direct command below is for a contributor who has cloned this repository. Start PowerShell at the cloned repository root, create only the external parent directory, and do not create the final run directory yourself:

```powershell
$workspace = (Get-Location).Path
$artifactParent = Join-Path (Split-Path -Parent $workspace) 'codex-orchestration-results'
New-Item -ItemType Directory -Force -Path $artifactParent | Out-Null
python .\plugins\codex-orchestration\skills\codex-orchestrator\scripts\run_orchestration.py `
  --workspace $workspace `
  --route worker,reviewer `
  --task "Implement the bounded change and run its tests." `
  --output-directory (Join-Path $artifactParent 'run-001')
```

The runtime rejects a reused output directory, an output directory inside (or containing) the workspace, and paths with a symbolic link, junction, or other reparse point. It creates and rechecks `events.jsonl`, `diagnostics.log`, `final.txt`, `dispatches.jsonl`, and `route-summary.json` in that external controller directory. Inspect all of them before reporting success; a final message by itself is not enough.

The controller rejects invalid/missing role configuration, route, rollout, thread, tuple, timestamp, event, final output, reviewer schema, and recovery evidence. It does not change global Codex configuration. Its external-PATH executable checks establish a safe location, not cryptographic identity: trust the host administrator and the `codex` executable available on that host. TOCTOU races and a malicious project or concurrent process with the same operating-system privileges are outside this public-beta threat model. On Windows hosts without symbolic-link creation privilege, local file-symlink tests are skipped; a directory junction is a different reparse-point mechanism and does not prove file-symlink coverage.
