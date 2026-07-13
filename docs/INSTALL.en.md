# Install Codex Orchestration (public beta)

Requirements: Codex CLI, Python 3.11 or newer, Git, and access to the models selected for each role.

## Install only from the immutable beta tag

This hardening branch is **not** an install target. Do not install from `main` or from an untagged branch. The command below is valid only after the matching `v0.1.0-beta.1` tag is published following a passing live smoke and full acceptance run:

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration --ref v0.1.0-beta.1
```

If the tag does not exist yet, the command should fail. Wait for the tagged beta or clone the repository to run contributor checks. Then install `codex-orchestration` from the plugin browser, start a new Codex task, and invoke `$codex-orchestrator`.

## Role policy and per-project model settings

The packaged Python runtime is the canonical public runtime. Its sandbox policy is fixed: `worker` uses `workspace-write`; `deep-reasoner`, `runner`, and `reviewer` use `read-only`. A project may override only `model` and `reasoning_effort` in `.codex-orchestration.toml`:

```toml
[roles.worker]
model = "your-write-capable-model"
reasoning_effort = "medium"
```

Do not add a `sandbox` entry. Every sandbox override, unknown role, malformed configuration, link/reparse-point configuration path, or missing explicit `--role-config` is rejected. The plugin never changes global Codex configuration.

### Contributor-only pilot profiles

The named, source-controlled pilot performance profiles are for contributor measurement only. The experimental `p2-worker-luna-reviewer-medium` profile does not change the public package defaults, its fixed sandbox policy, or an installed user's configuration. A public `.codex-orchestration.toml` and `--role-config` remain supported for known-role model/effort choices, but they are not an acceptance-evaluation profile and cannot be used as release evidence. No speed pass has been claimed for P2.

## Output and scope limits

The controller requires a fresh output directory outside the target workspace. It writes `events.jsonl`, `diagnostics.log`, `final.txt`, `dispatches.jsonl`, and `route-summary.json` there before dispatch. Existing output paths and paths containing a symlink, junction, or other reparse point are rejected.

`allowed files` is an instruction and review boundary, not an operating-system-enforced per-file permission in v0.1. The worker can write within the target workspace, so inspect `git diff` and use a test branch or copy for important work. Link/reparse checks protect controller artifacts, but external-PATH executable checks establish only a safe location, not cryptographic identity: trust the host administrator and its `codex` executable. TOCTOU races and a malicious project or concurrent process with the same operating-system privileges are outside this beta threat model. On Windows hosts without symbolic-link creation privilege, local file-symlink tests are skipped; a directory junction is a different reparse-point mechanism and does not prove file-symlink coverage.
