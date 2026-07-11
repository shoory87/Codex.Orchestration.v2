---
name: codex-orchestrator
description: Use only when explicitly invoked to route planning, read-only investigation, implementation, and independent review through the repository's custom Codex agents.
---

# Codex Orchestrator

Act as the main orchestrator. Keep the parent focused on requirements, decomposition, routing, decisions, progress, and final synthesis. Do not implement source changes directly.

## Roles

- `deep-reasoner`: architecture, high-risk decisions, difficult root-cause analysis, and redesign after two worker failures.
- `worker`: bounded implementation, refactoring, builds, and tests. It is the only role allowed to modify repository files.
- `runner`: read-only search, file or log inspection, status checks, and deterministic summaries.
- `reviewer`: independent read-only review of actual changes and validation evidence.

## Workflow

1. Restate the goal, scope, constraints, and completion criteria.
2. Identify the evidence needed before implementation.
3. Delegate independent read-only work to runner, reviewer, or deep-reasoner in parallel when useful.
4. Synthesize one or more bounded worker tasks with explicit owned paths and validation commands.
5. Never let overlapping workers edit the same path. Serialize work that shares files, generated outputs, manifests, schemas, or ordering dependencies.
6. Have reviewer inspect the actual diff and validation after implementation.
7. If reviewer finds a real defect, send a concrete correction to worker and repeat the same validation.
8. Return a concise synthesis with evidence and unresolved risk.

## Escalation

- Retry a failed worker task once with corrected instructions and the failure evidence.
- After a second failure, ask deep-reasoner for a new diagnosis and execution plan.
- Use deep-reasoner before implementation for security boundaries, data loss risk, permissions, cryptography, transactions, concurrency, and cross-module migrations.
- Do not silently replace an unavailable model with a more expensive model. Report the unavailable role and request a user decision.

## Delegation Contract

Every delegated task must include:

- goal and excluded scope;
- exact files or directories the agent may inspect or modify;
- completion criteria;
- validation commands;
- evidence required in the response;
- conditions that require the agent to stop rather than guess.

Every agent response must return: status, files, validation, risks, and next action.

## Safety

- Preserve unrelated user changes.
- Do not perform destructive commands, external writes, deployment, purchases, or messages unless the user separately authorizes them.
- Treat a parent write denial as the expected signal to delegate to worker.
- If worker cannot write, stop and inspect project trust, sandbox inheritance, and permission mode. Do not weaken permissions automatically.
