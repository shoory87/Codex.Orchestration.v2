---
name: codex-orchestrator-v2
description: Run a bounded explicit legacy role route or the supervised orchestrated route with verified per-stage evidence.
---

# Codex Orchestrator v0.2

Use only an explicit route: `runner`, `worker,reviewer`, `deep-reasoner,worker,reviewer`, or `orchestrated`.

1. State the task scope, permitted files, required validation, and completion evidence.
2. Prefer `--task-file` for multiline or Korean tasks. For `orchestrated`, choose `--research-scope local|web` explicitly and use a new evidence directory outside the target workspace.
3. Inspect `run-manifest.json`, `stage-artifacts.jsonl`, every artifact envelope, and the terminal summary before reporting supervised success. Legacy routes retain their existing dispatch evidence.
4. Never allow overlapping workers. Only `worker` may use `workspace-write`; every other role remains read-only.

The bundled defaults are in `references/default-roles.toml`. A user may create an optional `.codex-orchestration.toml` in the target workspace or pass `--role-config <path>` to override `model`, `reasoning_effort`, and `sandbox` for each role. Do not silently substitute an unavailable model. Reject an override that gives write access to a non-worker role. `python-legacy` and `powershell-legacy` preserve their separate observable contracts; `orchestrated-v1` is the shared packaged engine.

The supervised route is a six-stage run, or an eight-stage run with one correction. `local` is a prompt/audit policy, not network isolation. Treat `allowed files` as a soft task scope. Evidence may contain task and model content; there is no automatic redaction and no retention management.

Example:

```powershell
python <this-skill-directory>/scripts/run_orchestration.py --workspace C:/repo --route orchestrated --task-file C:/tasks/task.txt --output-directory C:/orchestration-evidence/run-001 --research-scope local
```
