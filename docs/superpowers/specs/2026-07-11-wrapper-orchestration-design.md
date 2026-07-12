# Codex Wrapper Orchestration Pilot Design

## Decision and context

The repository-scoped custom-agent files are valid, but the hosted Codex Desktop/CLI 0.144.1 collaboration schema exposes `task_name` and `fork_turns` without `agent_type`. Live preflights therefore created generic children that inherited the parent model instead of applying the role-specific model contract. A clean `codex_exec` origin and an explicit local v1 feature override did not change the hosted schema.

The approved pilot therefore switches the execution mechanism, not the role contract: a repository-scoped PowerShell wrapper launches one independent `codex exec` session per role with explicit model, reasoning, and sandbox arguments. The user continued the goal after this wrapper approach was presented as the recommended option.

## Goals

- Preserve the five-role recommendation already committed in `.codex/agents`.
- Make role model selection observable and enforceable on Codex CLI 0.144.1.
- Keep orchestration opt-in and repository-scoped.
- Support deterministic routes for the eight pilot cases.
- Allow one automatic worker correction after reviewer feedback.
- Fail closed when output, telemetry, route order, or the actual role tuple is missing or mismatched.

## Non-goals

- Do not install the pilot into `~/.codex`.
- Do not use hooks or `AGENTS.md`.
- Do not emulate native subagent threads in the Codex UI.
- Do not add external Python or PowerShell dependencies.
- Do not push, open a pull request, deploy, or publish the branch.

## Boundaries

- Windows PowerShell 5.1 is the supported shell.
- Python 3.14 standard library and `unittest` remain the approved test stack.
- Every evaluation case runs in its own pristine local Git clone.
- The wrapper temporarily removes Desktop-only Codex environment variables only inside the child invocation and restores the parent process environment in `finally`.
- Role sessions retain the active user configuration and receive an explicit model, sandbox, and `model_reasoning_effort` override. This preserves the Windows sandbox setup needed for the worker's `workspace-write` role.
- Role instructions are read from the isolated clone's `.codex/agents/<role>.toml` and embedded into the role prompt. No global trust entry is needed for the clone.

## Model routing

| Role | Model | Reasoning | Sandbox | Responsibility |
|---|---|---|---|---|
| Main route controller | deterministic PowerShell | none | no model tools | Route, context handoff, retry policy, evidence aggregation |
| `deep-reasoner` | `gpt-5.6-sol` | `xhigh` | `read-only` | High-risk diagnosis and architecture |
| `worker` | `gpt-5.6-terra` | `medium` | `workspace-write` | The only source-writing role |
| `runner` | `gpt-5.6-luna` | `low` | `read-only` | Search, inspection, and summaries |
| `reviewer` | `gpt-5.6-terra` | `high` | `read-only` | Independent diff and validation review |

The original Sol/high/read-only main recommendation remains useful for native interactive orchestration after the hosted schema supports role selection. The wrapper pilot itself uses deterministic routing so it does not spend a model call on route selection.

## Components

### `scripts/CodexOrchestration.Common.ps1`

Owns workspace path safety, role contract parsing, and session-file discovery.

### `scripts/CodexOrchestration.Session.ps1`

Owns prompt construction, child environment isolation, one role-session invocation, JSONL validation, and persisted rollout inspection. It returns a structured role result and never decides the overall route.

### `scripts/Invoke-CodexOrchestration.ps1`

Owns route sequencing, upstream context handoff, reviewer verdict parsing, one worker/reviewer correction cycle, aggregate artifacts, and route-level success. It accepts an explicit ordered role list so the evaluation matrix remains deterministic.

### `schemas/reviewer-output.schema.json`

Constrains reviewer output to an object containing:

- `verdict`: `approved` or `changes_required`;
- `summary`: nonempty string;
- `findings`: array of strings.

### `scripts/Invoke-PilotEvaluation.ps1`

Keeps the existing baseline path. The orchestrated path calls the wrapper in the isolated clone, consumes its aggregate artifacts, records `recovery_count`, and fails when the wrapper fails.

## Data flow

1. The caller supplies a task prompt, isolated workspace, ordered route, and output directory.
2. The wrapper reads each role's TOML contract from that workspace.
3. Each role receives its developer instructions, the original task, and only the completed upstream results needed for that role.
4. `codex exec` writes pure JSONL events, separate diagnostics, and a final response for the role.
5. The wrapper finds the new persisted rollout by thread ID and reads the actual model, reasoning effort, sandbox, timestamps, and completion state.
6. The actual tuple must equal the TOML contract before the next role starts.
7. A reviewer `approved` verdict completes the route. `changes_required` triggers one self-contained worker correction followed by one reviewer rerun.
8. The aggregate `final.txt` contains the last successful non-reviewer result. Aggregate JSONL, diagnostics, telemetry, and a route summary remain under the run directory.

## Route rules

- Cases 01-02: `runner`.
- Cases 03-06: `worker`, `reviewer`.
- Cases 07-08: `deep-reasoner`, `worker`, `reviewer`.
- A recovery may append exactly `worker`, `reviewer` once.
- A second reviewer rejection fails the route and requires manual intervention.
- Roles execute sequentially. There are no overlapping writes.

## Failure handling

The wrapper stops and returns failure when any of the following occurs:

- a role contract is missing or malformed;
- a role exits nonzero;
- stdout contains an invalid nonblank JSON line;
- a final response is absent or blank;
- the role thread ID cannot be identified;
- the persisted rollout is absent, incomplete, or reports a mismatched tuple;
- reviewer output violates its schema or requests a second correction;
- any requested path escapes the owned output directory or workspace.

Diagnostics remain separate from JSONL. Failures already produced by earlier roles remain available for inspection.

## Testing strategy

Deterministic tests use the existing executable Codex stub and a real temporary Git repository. Tests must first fail against the native-spawn evaluator and then pass after the wrapper is connected. Coverage includes:

- exact CLI model, effort, sandbox, and environment isolation per role;
- route order and context handoff;
- actual tuple mismatch rejection;
- invalid JSON, empty final response, and nonzero exit rejection;
- reviewer approval, one recovery, and second-rejection failure;
- independent workspace isolation and aggregate artifact paths;
- UTF-8 boundary preservation.

Wrapper-specific Python fixtures live in `tests/wrapper_test_support.py`, while reusable executable-stub behavior lives in `tests/fixtures/codex_stub_support.py`. This keeps each support module below the 250-pure-line ceiling before the recovery and evaluator tasks add more behavior.

After deterministic review, live acceptance runs the same six smoke rows as before: baseline and wrapper-orchestrated modes for cases 01, 03, and 07. The full sixteen-row matrix runs only when all smoke gates pass.

## Rollback

Remove the wrapper scripts, reviewer schema, wrapper tests, and evaluator integration commit. The existing native custom-agent files and orchestration skill remain independently removable using the repository's documented rollback procedure. No user-global file needs restoration.
