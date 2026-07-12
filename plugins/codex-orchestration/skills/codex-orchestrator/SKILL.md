---
name: codex-orchestrator
description: Run a bounded, explicit Codex role route for repository investigation, implementation, or independent review. Use when the user asks to coordinate runner, worker, reviewer, or deep-reasoner roles with recorded per-role model, reasoning, and sandbox settings.
---

# Codex Orchestrator

Use only an explicit route: `runner`, `worker,reviewer`, or `deep-reasoner,worker,reviewer`.

1. State the task scope, permitted files, required validation, and completion evidence.
2. From this skill directory, run `scripts/run_orchestration.py` with the target `--workspace`, route, task, and an output directory owned by the target workspace.
3. Inspect every dispatch's `events.jsonl`, `diagnostics.log`, and `final.txt` before reporting success.
4. Never allow overlapping workers. Only `worker` may use `workspace-write`; every other role remains read-only.

The bundled defaults are in `references/default-roles.toml`. A user may create an optional `.codex-orchestration.toml` in the target workspace or pass `--role-config <path>` to override `model`, `reasoning_effort`, and `sandbox` for each role. Do not silently substitute an unavailable model. Reject an override that gives write access to a non-worker role.

Example:

```powershell
python <this-skill-directory>\scripts\run_orchestration.py --workspace . --route worker,reviewer --task "Implement the bounded change and run its tests." --output-directory work\orchestration\run-001
```
