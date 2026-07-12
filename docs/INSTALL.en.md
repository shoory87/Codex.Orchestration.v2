# Install Codex Orchestration

Requirements: Codex CLI, Python 3.11 or newer, Git, and access to the models selected for each role.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration --ref main
```

Install `codex-orchestration` from the plugin browser, then start a new Codex task and invoke `$codex-orchestrator`.

The default roles are read-only except for `worker`. To choose models for one project, create `.codex-orchestration.toml` in that project:

```toml
[roles.worker]
model = "your-write-capable-model"
reasoning_effort = "medium"
sandbox = "workspace-write"
```

Specify every changed field explicitly. The plugin never changes global Codex configuration and rejects write access for any non-worker role.
