# Install Codex Orchestration

Requirements: Codex CLI, Python 3.11 or newer, Git, and access to the models selected for each role.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration.v2 --ref main
```

Install `codex-orchestration-v2` from the plugin browser, then start a new Codex task and invoke `$codex-orchestrator-v2`. v0.2 remains package version `0.2.0` and adds the supervised `orchestrated` route. v0.1 remains available through `$codex-orchestrator`.

The marketplace command changes Codex configured marketplace sources. `--ref main` is a mutable beta reference, not an immutable release. This is separate from runtime behavior: running the plugin does not modify global Codex configuration.

The default roles are read-only except for `worker`. To choose models for one project, create `.codex-orchestration.toml` in that project:

```toml
[roles.worker]
model = "your-write-capable-model"
reasoning_effort = "medium"
sandbox = "workspace-write"
```

Specify every changed field explicitly. The plugin never changes global Codex configuration and rejects write access for any non-worker role.

The existing routes preserve their `python-legacy` or `powershell-legacy` contract. For a supervised `orchestrated-v1` run, place the UTF-8/no-BOM task in a file and select a new evidence directory outside the target workspace:

```powershell
python plugins/codex-orchestration-v2/skills/codex-orchestrator-v2/scripts/run_orchestration.py --workspace C:/repo --route orchestrated --task-file C:/tasks/task.txt --output-directory C:/orchestration-evidence/run-001 --research-scope local
```

The normal flow is a six-stage run; one correction produces an eight-stage run. `local` is a prompt/audit choice and is not network isolation. `allowed files` is a soft task scope. Evidence may contain sensitive task/model content, with no automatic redaction and no retention management.

This remains a public beta. Windows live evidence is distinct from macOS/Linux package evidence, and feature-row success is distinct from the full acceptance gate. Installation performs no publish, tag, deploy, or merge; rollback means uninstalling the plugin and, if desired, removing its marketplace source. Run evidence is not deleted automatically.
