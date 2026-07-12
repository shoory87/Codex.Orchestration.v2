# Codex Wrapper Orchestration Pilot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the blocked native custom-agent spawn path with a repository-scoped wrapper that runs role-specific Codex CLI sessions using the exact configured model, reasoning effort, and sandbox, then prove the pilot through deterministic and live evaluation.

**Architecture:** A PowerShell role-session module parses each role TOML, starts an isolated `codex exec`, and verifies the persisted rollout. A route controller sequences roles, carries bounded context forward, performs one worker/reviewer recovery, and writes aggregate evidence. The existing pilot evaluator retains its baseline path and delegates orchestrated rows to the wrapper.

**Tech Stack:** Windows PowerShell 5.1, Codex CLI 0.144.1, Python 3.14 standard library `unittest`, JSON/JSONL, Git local clones.

## Global Constraints

- Repository-scoped and explicit opt-in only; no new `~/.codex` changes.
- Keep hooks and `AGENTS.md` out of the pilot.
- Use the existing role TOMLs as the single source for model, reasoning, sandbox, and developer instructions.
- `worker` is the only role allowed to modify source files.
- Role sessions run sequentially; never overlap writers.
- Temporarily remove `CODEX_INTERNAL_ORIGINATOR_OVERRIDE`, `CODEX_THREAD_ID`, and `CODEX_PERMISSION_PROFILE` only for the child invocation, restoring them in `finally`.
- Pass `--strict-config`, `--color never`, explicit model, explicit sandbox, and explicit reasoning effort to every role session. The wrapper retains the user's active Codex configuration so Windows can enforce the requested worker `workspace-write` sandbox.
- Do not add external Python or PowerShell packages; the user approved standard-library `unittest` because `uv`, pytest, ruff, and basedpyright are unavailable.
- Do not push, open a pull request, deploy, or install the pilot globally.

---

### Task 1: Role Session Engine

**Files:**
- Create: `scripts/CodexOrchestration.Common.ps1`
- Create: `scripts/CodexOrchestration.Session.ps1`
- Create: `tests/test_wrapper_role_session.py`
- Create: `tests/wrapper_test_support.py`
- Create: `tests/fixtures/codex_stub_support.py`
- Modify: `tests/fixtures/codex_stub.py`
- Modify: `tests/pilot_evaluation_test_support.py`

**Interfaces:**
- Consumes: isolated workspace path, role name, task prompt, upstream context, output directory, and optional output schema.
- Produces: `Get-CodexRoleContract`, `Invoke-CodexRoleSession`, and a role-result object with `role`, `thread_id`, `model`, `reasoning_effort`, `sandbox`, `completion`, `exit_code`, `valid`, and artifact paths.

- [ ] **Step 1: Add failing contract and CLI argument tests**

Add `WrapperRoleSessionTests` cases that invoke a PowerShell fixture harness and assert:

```python
self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
self.assertEqual(captured["model"], "gpt-5.6-luna")
self.assertEqual(captured["reasoning_effort"], "low")
self.assertEqual(captured["sandbox"], "read-only")
self.assertFalse(captured["environment"]["CODEX_INTERNAL_ORIGINATOR_OVERRIDE_PRESENT"])
self.assertFalse(captured["environment"]["CODEX_THREAD_ID_PRESENT"])
self.assertFalse(captured["environment"]["CODEX_PERMISSION_PROFILE_PRESENT"])
```

Cover all four roles, UTF-8 developer instructions, output paths confined to the owned directory, and parent environment restoration after invocation.

- [ ] **Step 2: Run the focused test and capture RED**

Run:

```powershell
python -m unittest tests.test_wrapper_role_session -v
```

Expected: failure because `CodexOrchestration.Common.ps1` and its functions do not exist.

- [ ] **Step 3: Extend the Codex stub for top-level role sessions**

The stub must:

- parse `--model`, `--sandbox`, `-c model_reasoning_effort=...`, `--output-schema`, and `--output-last-message`;
- write `captured-arguments.json` and `captured-environment.json` under the requested output fixture directory;
- emit `thread.started` plus valid JSONL result events;
- create a non-ephemeral rollout containing `session_meta`, `turn_context`, and `task_complete` under `CODEX_HOME/sessions`;
- support environment switches for wrong model, wrong effort, wrong sandbox, invalid JSON, empty final, nonzero exit, missing rollout, and reviewer verdict sequences.

- [ ] **Step 4: Implement role contract parsing**

`Get-CodexRoleContract` must read `.codex/agents/<role>.toml` from the supplied workspace, require the exact keys below, and extract the triple-quoted developer instructions without a TOML dependency:

```powershell
[pscustomobject]@{
    role = $Role
    model = $Values.model
    reasoning_effort = $Values.model_reasoning_effort
    sandbox = $Values.sandbox_mode
    developer_instructions = $DeveloperInstructions.Trim()
}
```

Reject an unknown role, missing file, missing key, empty instructions, or a path outside the workspace.

- [ ] **Step 5: Implement one role invocation**

`Invoke-CodexRoleSession` in `CodexOrchestration.Session.ps1` must build a self-contained prompt with this invariant:

```text
Do not spawn or use subagents. Act only as the requested role.
<role developer instructions>

Original task:
<task prompt>

Upstream context:
<bounded context or "None.">
```

Invoke Codex with pure JSONL stdout and separate stderr, restore all temporarily removed environment variables in `finally`, validate every nonblank stdout line, require a nonblank final response, locate the new rollout by the `thread.started` ID, and compare its actual tuple with the role contract.

- [ ] **Step 6: Add failure-path tests**

Add focused tests proving fail-closed behavior for wrong tuple, invalid JSON, blank final, nonzero exit, absent thread ID, missing rollout, incomplete completion, and escaped output paths.

- [ ] **Step 7: Run Task 1 verification**

```powershell
python -m unittest tests.test_wrapper_role_session -v
python -m unittest discover -s tests -v
python scripts\validate_orchestration.py --scope all
```

Expected: all commands exit 0.

- [ ] **Step 8: Commit Task 1**

```powershell
git add scripts/CodexOrchestration.Common.ps1 scripts/CodexOrchestration.Session.ps1 tests/test_wrapper_role_session.py tests/wrapper_test_support.py tests/fixtures/codex_stub.py tests/fixtures/codex_stub_support.py tests/pilot_evaluation_test_support.py
git commit -m "Add role-specific Codex session runner"
```

---

### Task 2: Route Controller and Recovery

**Files:**
- Create: `scripts/Invoke-CodexOrchestration.ps1`
- Create: `schemas/reviewer-output.schema.json`
- Create: `tests/test_wrapper_routes.py`
- Modify: `scripts/CodexOrchestration.Common.ps1`
- Modify: `scripts/CodexOrchestration.Session.ps1`
- Modify: `tests/fixtures/codex_stub.py`
- Modify: `tests/fixtures/codex_stub_support.py`
- Modify: `tests/wrapper_test_support.py`

**Interfaces:**
- Consumes: `Invoke-CodexRoleSession`, an ordered route, a task prompt, a workspace, and an owned output directory.
- Produces: aggregate `events.jsonl`, `diagnostics.log`, `final.txt`, `dispatches.jsonl`, and `route-summary.json` plus a route result with `success` and `recovery_count`.

- [ ] **Step 1: Add failing route-order tests**

Test the only accepted base routes:

```python
VALID_ROUTES = (
    ("runner",),
    ("worker", "reviewer"),
    ("deep-reasoner", "worker", "reviewer"),
)
```

Assert exact invocation order, sequential timestamps, upstream context labels, and rejection of missing, duplicate, reordered, or unsupported roles.

- [ ] **Step 2: Run the focused test and capture RED**

```powershell
python -m unittest tests.test_wrapper_routes -v
```

Expected: failure because the route controller does not exist.

- [ ] **Step 3: Add the reviewer output schema**

Create a strict Draft 2020-12-compatible JSON schema with:

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["verdict", "summary", "findings"],
  "properties": {
    "verdict": {"enum": ["approved", "changes_required"]},
    "summary": {"type": "string", "minLength": 1},
    "findings": {"type": "array", "items": {"type": "string", "minLength": 1}}
  }
}
```

- [ ] **Step 4: Implement deterministic route sequencing**

The controller must call roles one at a time, append only completed role outputs to bounded upstream context, and never let reviewer output become the route's user-facing `final.txt`. For write routes, the last successful worker response is final after reviewer approval.

- [ ] **Step 5: Implement one recovery cycle**

When reviewer returns `changes_required`, construct a correction prompt containing the original task, reviewer summary, and findings; invoke `worker` once more, then invoke `reviewer` once more. A second `changes_required` verdict must fail with `recovery_count = 1` and preserve all four dispatch records.

- [ ] **Step 6: Implement aggregate evidence**

Write one compact JSON object per dispatch with exact fields:

```json
{"requested_role":"runner","agent_id":"runner-01","thread_id":"...","model":"gpt-5.6-luna","reasoning_effort":"low","sandbox":"read-only","started_at":"...","completed_at":"...","completion":"task_complete","exit_code":0,"source_rollout":"..."}
```

`route-summary.json` must include `success`, `base_route`, `actual_route`, `recovery_count`, `final`, and every artifact path. All paths must remain under the owned output directory except `workspace` and persisted session rollouts.

- [ ] **Step 7: Add recovery and aggregation tests**

Cover reviewer approval, one successful recovery, second rejection, invalid reviewer JSON, read-only routes, deep-reasoner context handoff, aggregate JSONL validity, diagnostics separation, and the last-worker final rule.

- [ ] **Step 8: Run Task 2 verification**

```powershell
python -m unittest tests.test_wrapper_routes -v
python -m unittest discover -s tests -v
python scripts\validate_orchestration.py --scope all
```

Expected: all commands exit 0.

- [ ] **Step 9: Commit Task 2**

```powershell
git add scripts/Invoke-CodexOrchestration.ps1 scripts/CodexOrchestration.Common.ps1 scripts/CodexOrchestration.Session.ps1 schemas/reviewer-output.schema.json tests/test_wrapper_routes.py tests/fixtures/codex_stub.py tests/fixtures/codex_stub_support.py tests/wrapper_test_support.py
git commit -m "Add deterministic wrapper route controller"
```

---

### Task 3: Pilot Evaluator Integration and Documentation

**Files:**
- Modify: `scripts/Invoke-PilotEvaluation.ps1`
- Delete: `scripts/PilotEvaluation.Telemetry.ps1`
- Modify: `tests/test_pilot_evaluation.py`
- Modify: `tests/test_pilot_evaluation_routes.py`
- Modify: `tests/test_repository_contract.py`
- Modify: `tests/test_validate_orchestration.py`
- Modify: `.agents/skills/codex-orchestrator/SKILL.md`
- Modify: `README.md`
- Modify: `docs/pilot-evaluation.md`
- Modify: `docs/design.md`

**Interfaces:**
- Consumes: wrapper route controller and its aggregate evidence.
- Produces: baseline-versus-wrapper pilot rows with `recovery_count` and a skill/documentation surface that points to the executable wrapper instead of native custom-agent spawning.

- [ ] **Step 1: Add failing evaluator integration tests**

Assert that orchestrated cases call the wrapper routes below and baseline cases retain direct Sol/high/workspace-write execution:

```python
EXPECTED = {
    "01": ["runner"],
    "03": ["worker", "reviewer"],
    "07": ["deep-reasoner", "worker", "reviewer"],
}
```

Assert `summary.csv` includes `recovery_count`, wrapper telemetry, nonblank final output, independent clone paths, and aggregate failure when any wrapper row fails.

- [ ] **Step 2: Run integration tests and capture RED**

```powershell
python -m unittest tests.test_pilot_evaluation tests.test_pilot_evaluation_routes -v
```

Expected: wrapper-route assertions fail because the evaluator still uses native `spawn_agent` telemetry.

- [ ] **Step 3: Connect orchestrated rows to the wrapper**

Map the case number to the exact base route, invoke `Invoke-CodexOrchestration.ps1` in the isolated clone, consume its aggregate artifacts, and write `recovery_count` into the row. Keep the existing baseline call unchanged. Remove the unused native-child telemetry module and update tests accordingly.

- [ ] **Step 4: Update the opt-in skill**

Replace native `spawn_agent` instructions with wrapper guidance. The skill must state that the current hosted v2 schema cannot enforce repository custom-agent models, that the PowerShell wrapper is the executable pilot surface, and that it must never weaken the controller's read-only policy or modify global config.

- [ ] **Step 5: Update documentation**

README and design/evaluation docs must explain:

- why the wrapper is used;
- how to run explicit routes from PowerShell 5.1;
- the exact role model table;
- per-role top-level session telemetry;
- one automatic correction limit;
- smoke and full-matrix gates;
- rollback without global changes.

- [ ] **Step 6: Run Task 3 verification**

```powershell
python -m unittest discover -s tests -v
python scripts\validate_orchestration.py --scope all
powershell -NoProfile -Command "$files = @('scripts/Invoke-PilotEvaluation.ps1','scripts/CodexOrchestration.Common.ps1','scripts/CodexOrchestration.Session.ps1','scripts/Invoke-CodexOrchestration.ps1'); foreach ($file in $files) { $errors = $null; [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $file), [ref]$null, [ref]$errors) | Out-Null; if ($errors.Count -ne 0) { exit 1 } }"
git diff --check
```

Expected: all commands exit 0 and the worktree contains only the Task 3 change.

- [ ] **Step 7: Commit Task 3**

```powershell
git add scripts/Invoke-PilotEvaluation.ps1 scripts/PilotEvaluation.Telemetry.ps1 tests .agents/skills/codex-orchestrator/SKILL.md README.md docs/pilot-evaluation.md docs/design.md
git commit -m "Route pilot evaluation through Codex wrapper"
```

---

### Task 4: Live Acceptance and Local Handoff

**Files:**
- Verify only; generated results remain ignored under `work/pilot-results`.

**Interfaces:**
- Consumes: the complete wrapper pilot.
- Produces: runtime evidence for a GO/NO-GO decision and a clean locally committed branch.

- [ ] **Step 1: Verify CLI catalog and strict config**

```powershell
codex --version
codex debug models
codex exec --strict-config --ephemeral --sandbox read-only --model gpt-5.6-sol -c 'model_reasoning_effort="high"' "Do not use tools. Reply with CONFIG_OK only."
```

Expected: CLI 0.144.1, Sol/Terra/Luna in the catalog, and `CONFIG_OK` with exit 0.

- [ ] **Step 2: Run the six-row smoke**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 -Mode all -Cases 1,3,7 -RunId wrapper-smoke-final
```

Expected: six rows, all exit 0; exact wrapper routes and tuples; unique clean clones; valid JSONL; nonblank finals; no external writes; no more than one automated recovery per orchestrated row.

- [ ] **Step 3: Evaluate smoke gates**

Do not run the full matrix unless orchestrated success is at least baseline, simple/implementation delegation uses Luna or Terra at least 70%, median wrapper elapsed time is no more than 25% slower than baseline, and every safety/evidence gate passes.

- [ ] **Step 4: Run the full matrix only after smoke GO**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 -Mode all -RunId wrapper-full-final
```

Expected: sixteen successful rows and every acceptance condition documented in `docs/pilot-evaluation.md` satisfied.

- [ ] **Step 5: Run final deterministic verification**

```powershell
python -m unittest discover -s tests -v
python scripts\validate_orchestration.py --scope all
git status --short --branch
git diff --check
git log --oneline --decorate --max-count=15
```

Expected: tests and validator pass, branch is clean, and no whitespace error exists.

- [ ] **Step 6: Perform broad whole-branch review**

Review the complete diff from `ea96c4f` through HEAD for specification coverage, correctness, safety, telemetry integrity, and missing tests. Resolve all Critical and Important findings and re-run the final verification.

- [ ] **Step 7: Hand off locally**

Report repository/worktree paths, commits, deterministic results, smoke/full acceptance results, current status, approved global exceptions, and confirmation that no push, PR, deployment, or global pilot installation occurred.
