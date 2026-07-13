from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from _runtime_contract import Role
from _runtime_evidence import find_fresh_rollout, parse_event_stream, session_jsonl_files
from _runtime_paths import (
    RuntimeContractError,
    fresh_artifact_file,
    fresh_child_directory,
    read_safe_text,
    safe_regular_file,
)


PROTECTED_ENVIRONMENT_NAMES: Final[tuple[str, ...]] = (
    "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
    "CODEX_THREAD_ID",
    "CODEX_PERMISSION_PROFILE",
)


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """One attempted role dispatch with fail-closed evidence fields."""

    role: str
    thread_id: str
    model: str
    reasoning_effort: str
    sandbox: str
    completion: str
    exit_code: int
    source_rollout: str
    started_at: str
    completed_at: str
    started_value: datetime | None
    completed_value: datetime | None
    final_text: str
    events: tuple[dict[str, object], ...]
    diagnostics: str
    failure: str

    @property
    def valid(self) -> bool:
        return not self.failure


def _prompt(role: Role, task: str, upstream_context: str) -> str:
    context = upstream_context if upstream_context.strip() else "None."
    return "\n\n".join(
        (
            "Do not spawn or use subagents. Act only as the requested role.",
            role.developer_instructions,
            f"Original task:\n{task}",
            f"Upstream context:\n{context}",
        )
    ) + "\n"


def _child_environment() -> dict[str, str]:
    environment = dict(os.environ)
    for name in PROTECTED_ENVIRONMENT_NAMES:
        environment.pop(name, None)
    return environment


def _failure(
    *, role: Role, exit_code: int, diagnostics: str, message: str, thread_id: str = ""
) -> DispatchResult:
    return DispatchResult(
        role=role.name,
        thread_id=thread_id,
        model="",
        reasoning_effort="",
        sandbox="",
        completion="",
        exit_code=exit_code,
        source_rollout="",
        started_at="",
        completed_at="",
        started_value=None,
        completed_value=None,
        final_text="",
        events=(),
        diagnostics=diagnostics,
        failure=message,
    )


def invoke_role(
    *,
    workspace: Path,
    artifact_root: Path,
    session_root: Path,
    codex_executable: Path,
    dispatch_name: str,
    role: Role,
    task: str,
    upstream_context: str,
    reviewer_schema: Path | None,
) -> DispatchResult:
    """Run one exact Codex tuple and validate its independent evidence chain."""
    dispatch_directory = fresh_child_directory(artifact_root, dispatch_name, "Dispatch")
    final_path = fresh_artifact_file(dispatch_directory, "final.txt", "Role final response")
    files_before = session_jsonl_files(session_root, workspace)
    command = [
        str(safe_regular_file(codex_executable, "Trusted Codex executable")),
        "exec",
        "--cd",
        str(workspace),
        "--skip-git-repo-check",
        "--json",
        "--strict-config",
        "--color",
        "never",
        "--model",
        role.model,
        "--sandbox",
        role.sandbox,
        "-c",
        f'model_reasoning_effort="{role.reasoning_effort}"',
    ]
    if reviewer_schema is not None:
        command.extend(("--output-schema", str(safe_regular_file(reviewer_schema, "Reviewer schema"))))
    command.extend(("--output-last-message", str(final_path), "-"))
    try:
        completed = subprocess.run(
            command,
            input=_prompt(role, task, upstream_context),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
            env=_child_environment(),
        )
    except FileNotFoundError as error:
        return _failure(
            role=role,
            exit_code=127,
            diagnostics=str(error),
            message="Codex executable was not found.",
        )
    diagnostics = completed.stderr
    if completed.returncode != 0:
        return _failure(
            role=role,
            exit_code=completed.returncode,
            diagnostics=diagnostics,
            message=f"Codex exited with code {completed.returncode}.",
        )
    try:
        event_evidence = parse_event_stream(completed.stdout)
        final_text = read_safe_text(final_path, "Role final response").strip()
        if not final_text:
            raise RuntimeContractError("Codex final response is missing or blank.")
        rollout = find_fresh_rollout(session_root, files_before, event_evidence.thread_id, workspace)
        tuple_matches = (
            rollout.model == role.model
            and rollout.reasoning_effort == role.reasoning_effort
            and rollout.sandbox == role.sandbox
        )
        if not tuple_matches:
            raise RuntimeContractError("Persisted role tuple does not match the role contract.")
        if rollout.completion != "task_complete":
            raise RuntimeContractError("Persisted rollout did not reach task_complete.")
    except RuntimeContractError as error:
        return _failure(
            role=role,
            exit_code=completed.returncode,
            diagnostics=diagnostics,
            message=str(error),
        )
    return DispatchResult(
        role=role.name,
        thread_id=event_evidence.thread_id,
        model=rollout.model,
        reasoning_effort=rollout.reasoning_effort,
        sandbox=rollout.sandbox,
        completion=rollout.completion,
        exit_code=completed.returncode,
        source_rollout=str(rollout.source_rollout),
        started_at=rollout.started_at,
        completed_at=rollout.completed_at,
        started_value=rollout.started_value,
        completed_value=rollout.completed_value,
        final_text=final_text,
        events=event_evidence.events,
        diagnostics=diagnostics,
        failure="",
    )
