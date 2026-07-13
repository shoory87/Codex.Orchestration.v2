---
name: codex-orchestrator
description: Use only when explicitly invoked to run a deterministic repository-scoped Codex wrapper route for investigation, implementation, and independent review.
---

# Codex Orchestrator

The current hosted v2 schema cannot select repository custom-agent types or enforce their model contracts. Do not use native `spawn_agent` for this pilot. The installed public plugin's canonical executable is its bundled Python `scripts/run_orchestration.py`. This repository's `scripts/Invoke-CodexOrchestration.ps1` remains the Windows pilot-evaluation harness. Both start one top-level Codex session per role and validate persisted role-session evidence under `CODEX_HOME/sessions` for model, reasoning effort, sandbox, timestamps, completion, and final output.

## Roles

- `deep-reasoner`: architecture, high-risk decisions, difficult root-cause analysis, and redesign after two worker failures.
- `worker`: bounded implementation, refactoring, builds, and tests. It is the only role allowed to modify repository files.
- `runner`: read-only search, file or log inspection, status checks, and deterministic summaries.
- `reviewer`: independent read-only review of actual changes and validation evidence.

## Workflow

1. Restate the goal, scope, constraints, and completion criteria.
2. Choose exactly one supported base route: `runner`; `worker,reviewer`; or `deep-reasoner,worker,reviewer`.
3. For public plugin use, invoke the bundled Python runtime with the target workspace, comma-delimited route, task prompt, and a fresh controller-owned output directory outside that workspace. Use this repository's PowerShell wrapper only for the Windows pilot harness.
4. Never let overlapping workers edit the same path. The wrapper runs every role sequentially and permits only `worker` to use `workspace-write`.
5. Consume `route-summary.json`, `dispatches.jsonl`, `events.jsonl`, `diagnostics.log`, and `final.txt`; do not infer success from a final message alone.
6. If reviewer requests changes, allow the controller's one automatic worker/reviewer correction only. A second rejection fails the route.
7. When the original task explicitly requires a response shape or exact format, return only that requested format. When no response format is prescribed, return status, files, validation, risks, and next action.

```powershell
$workspace = (Get-Location).Path
$outputParent = Join-Path (Split-Path -Parent $workspace) 'orchestration-output'
New-Item -ItemType Directory -Path $outputParent -Force | Out-Null
$output = Join-Path $outputParent ("example-{0}" -f [guid]::NewGuid().ToString('N'))
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-CodexOrchestration.ps1 `
  -Workspace $workspace `
  -Route 'worker,reviewer' `
  -TaskPrompt 'Implement the bounded change and verify it.' `
  -OutputDirectory $output
```

The public Python runtime rejects an output directory that already exists, is inside (or contains) the workspace, or uses a symbolic link, junction, or other reparse point. Its aggregate evidence is `events.jsonl`, `diagnostics.log`, `final.txt`, `dispatches.jsonl`, and `route-summary.json` in that external directory.

## Escalation

- Use the deep-reasoner route before implementation for security boundaries, data loss risk, permissions, cryptography, transactions, concurrency, and cross-module migrations.
- Do not silently replace an unavailable model or role. The wrapper must fail closed on a tuple mismatch.

## Delegation Contract

Every delegated task must include:

- goal and excluded scope;
- exact files or directories the agent may inspect or modify;
- completion criteria;
- validation commands;
- evidence required in the response;
- conditions that require the agent to stop rather than guess.

Every agent response must follow the original task's response contract. When the original task explicitly requires a response shape or exact format, return only that requested format. When no response format is prescribed, return status, files, validation, risks, and next action.

## Safety

- Preserve unrelated user changes.
- Do not perform destructive commands, external writes, deployment, purchases, or messages unless the user separately authorizes them.
- Never weaken the controller's read-only policy or grant write access to deep-reasoner, runner, or reviewer.
- The exact fixed policy is `worker=workspace-write`; `deep-reasoner=read-only`; `runner=read-only`; `reviewer=read-only`. Project role configuration may change only a known role's model and reasoning effort, never `sandbox`.
- If worker cannot write, stop and inspect project trust, sandbox inheritance, and permission mode. Do not weaken permissions automatically.
- The wrapper does not modify global config or policy files. Normal role-session rollout persistence under `CODEX_HOME/sessions` is expected evidence, not a configuration change; the wrapper remains repository-scoped and explicit opt-in only.
- Requested/allowed file paths are a task and review contract, not an OS-enforced per-file capability in v0.1. Inspect `git diff` after work. Link/reparse checks protect controller-owned artifacts, but external-PATH executable checks establish only a safe location, not cryptographic identity; trust the host administrator and its `codex` executable. TOCTOU races and a malicious project or concurrent process with the same OS privileges are outside this beta threat model. On Windows hosts without symbolic-link creation privilege, local file-symlink tests are skipped; a directory junction is a different reparse-point mechanism and does not prove file-symlink coverage.
