---
name: codex-orchestrator-v2
description: Use only when explicitly invoked to run a deterministic legacy route or the supervised orchestrated route.
---

# Codex Orchestrator v0.2

The current hosted v2 schema cannot select repository custom-agent types or enforce their model contracts. Do not use native `spawn_agent` for this pilot. `scripts/Invoke-CodexOrchestration.ps1` is the Windows adapter over the packaged Python engine: it starts one top-level Codex session per role. Normal Codex role sessions persist rollouts under `CODEX_HOME/sessions`; the engine verifies those records for the model, reasoning effort, sandbox, timestamps, completion, and final output.

The three existing routes retain the `powershell-legacy` behavior. The opt-in `orchestrated` route uses the shared `orchestrated-v1` six-stage flow, with an eight-stage flow when one reviewer correction is required. The installable Python entrypoint likewise preserves `python-legacy` behavior for the three existing routes.

## Roles

- `deep-reasoner`: architecture, high-risk decisions, initial/implementation plans, and the final supervised report.
- `worker`: bounded implementation, refactoring, builds, and tests. It is the only role allowed to modify repository files.
- `runner`: read-only search, file or log inspection, status checks, and deterministic summaries.
- `reviewer`: independent read-only review of actual changes and validation evidence.

## Workflow

1. Restate the goal, scope, constraints, and completion criteria.
2. Choose one legacy route (`runner`; `worker,reviewer`; or `deep-reasoner,worker,reviewer`) or the supervised `orchestrated` route.
3. Invoke the wrapper from Windows PowerShell 5.1. For supervised runs, choose `-ResearchScope local|web` and a new controller-owned output directory outside the target workspace.
4. Never let overlapping workers edit the same path. The wrapper runs every role sequentially and permits only `worker` to use `workspace-write`.
5. For legacy routes consume `route-summary.json`, `dispatches.jsonl`, `events.jsonl`, diagnostics, and final output. For supervised runs consume `run-manifest.json`, `stage-artifacts.jsonl`, every artifact envelope, and the terminal summary. Never infer success from a final message alone.
6. If reviewer requests changes, allow the controller's one correction only. A second rejection fails the route.
7. When the original task explicitly requires a response shape or exact format, return only that requested format. When no response format is prescribed, return status, files, validation, risks, and next action.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-CodexOrchestration.ps1 `
  -Workspace (Get-Location).Path `
  -Route 'orchestrated' `
  -TaskPrompt 'Implement the bounded change and verify it.' `
  -OutputDirectory 'C:\orchestration-evidence\run-001' `
  -ResearchScope 'local'
```

The research scope is a prompt/audit policy, not network isolation. `allowed files` is a soft task scope rather than path enforcement. Artifacts can contain task and model content; there is no automatic redaction and no retention management.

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
- If worker cannot write, stop and inspect project trust, sandbox inheritance, and permission mode. Do not weaken permissions automatically.
- Runtime execution does not modify global config or policy files. Marketplace installation separately changes configured marketplace sources. Normal role-session rollout persistence under `CODEX_HOME/sessions` is expected evidence, not a configuration change; the wrapper remains repository-scoped and explicit opt-in only.
