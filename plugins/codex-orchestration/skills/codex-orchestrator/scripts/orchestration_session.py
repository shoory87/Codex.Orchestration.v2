"""Invoke and verify one top-level Codex role session."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from orchestration_process import (
    ProcessInvocation,
    ProcessPaths,
    run_process,
    stdout_thread,
)
from orchestration_rollout import (
    VerifiedRollout,
    find_fresh_rollout,
    snapshot_rollouts,
    timestamps_are_sequential,
)
from orchestration_session_types import (
    ArtifactPath,
    CodexExecutable,
    OutputDirectory,
    SchemaPath,
    SessionEvidence,
    SessionInvocationError,
    SessionOutcome,
    SessionRequest,
    SessionRequestError,
    SessionResult,
    SessionRolloutError,
    SessionStdoutError,
    StageContext,
    StageName,
    TaskText,
    ThreadId,
    TimestampText,
    WorkspacePath,
)


PROTECTED_ENVIRONMENT: Final = (
    "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
    "CODEX_THREAD_ID",
    "CODEX_PERMISSION_PROFILE",
)


def invoke_role_session(request: SessionRequest) -> SessionResult:
    """Invoke one role session and bind it to fresh persisted evidence."""
    workspace = Path(request.workspace).resolve(strict=True)
    output = Path(request.output_directory).resolve()
    output.mkdir(parents=True, exist_ok=True)
    events_path = output / "events.jsonl"
    diagnostics_path = output / "diagnostics.log"
    final_path = output / "final.txt"
    for artifact in (events_path, diagnostics_path, final_path):
        artifact.unlink(missing_ok=True)
    schema = _resolve_schema(request.output_schema)
    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    session_root = codex_home / "sessions"
    snapshots = snapshot_rollouts(session_root)
    paths = ProcessPaths(workspace, events_path, diagnostics_path, final_path, schema)
    child_environment = os.environ.copy()
    for name in PROTECTED_ENVIRONMENT:
        child_environment.pop(name, None)
    try:
        completed = run_process(
            ProcessInvocation(
                request=request,
                paths=paths,
                environment=child_environment,
            )
        )
    except OSError as error:
        raise SessionInvocationError(
            command=request.codex_executable.command,
            reason=str(error),
        ) from error
    with events_path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(completed.stdout)
    with diagnostics_path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(completed.stderr)
    if completed.timed_out:
        return _failure_result(
            request,
            _FailureEvidence(
                outcome=SessionOutcome.PROCESS_TIMEOUT,
                exit_code=completed.returncode,
                events=events_path,
                diagnostics=diagnostics_path,
                final=final_path,
                schema=schema,
                reason="Codex process exceeded the caller-selected timeout",
                thread_id=None,
            ),
        )
    try:
        thread_id = stdout_thread(completed.stdout)
    except SessionStdoutError as error:
        return _failure_result(
            request,
            _FailureEvidence(
                outcome=SessionOutcome.STDOUT_INVALID,
                exit_code=completed.returncode,
                events=events_path,
                diagnostics=diagnostics_path,
                final=final_path,
                schema=schema,
                reason=str(error),
                thread_id=None,
            ),
        )
    try:
        rollout = find_fresh_rollout(session_root, snapshots, thread_id)
    except SessionRolloutError as error:
        return _failure_result(
            request,
            _FailureEvidence(
                outcome=SessionOutcome.ROLLOUT_INVALID,
                exit_code=completed.returncode,
                events=events_path,
                diagnostics=diagnostics_path,
                final=final_path,
                schema=schema,
                reason=str(error),
                thread_id=thread_id,
            ),
        )
    evidence = SessionEvidence(
        thread_id=thread_id,
        model=rollout.model,
        reasoning_effort=rollout.effort,
        sandbox=rollout.sandbox,
        completion=rollout.completion,
        events=ArtifactPath(events_path),
        diagnostics=ArtifactPath(diagnostics_path),
        final=ArtifactPath(final_path),
        source_rollout=ArtifactPath(rollout.path),
        started_at=rollout.started_at,
        completed_at=rollout.completed_at,
        output_schema=SchemaPath(schema) if schema is not None else None,
    )
    outcome = _outcome(request, _ChildEvidence(completed.returncode, final_path), rollout)
    return SessionResult(
        role=request.role,
        outcome=outcome,
        valid=outcome is SessionOutcome.SUCCESS,
        exit_code=completed.returncode,
        evidence=evidence,
    )


def _resolve_schema(schema: SchemaPath | None) -> Path | None:
    return None if schema is None else Path(schema).resolve(strict=True)


@dataclass(frozen=True, slots=True)
class _FailureEvidence:
    outcome: SessionOutcome
    exit_code: int
    events: Path
    diagnostics: Path
    final: Path
    schema: Path | None
    reason: str
    thread_id: ThreadId | None


@dataclass(frozen=True, slots=True)
class _ChildEvidence:
    exit_code: int
    final: Path


def _failure_result(request: SessionRequest, failure: _FailureEvidence) -> SessionResult:
    with failure.diagnostics.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(failure.reason + "\n")
    return SessionResult(
        role=request.role,
        outcome=failure.outcome,
        valid=False,
        exit_code=failure.exit_code,
        evidence=SessionEvidence(
            thread_id=failure.thread_id,
            model="", reasoning_effort="", sandbox="", completion="",
            events=ArtifactPath(failure.events),
            diagnostics=ArtifactPath(failure.diagnostics),
            final=ArtifactPath(failure.final),
            source_rollout=None, started_at="", completed_at="",
            output_schema=SchemaPath(failure.schema) if failure.schema is not None else None,
        ),
    )


def _outcome(
    request: SessionRequest,
    child: _ChildEvidence,
    rollout: VerifiedRollout,
) -> SessionOutcome:
    try:
        final_valid = child.final.is_file() and bool(child.final.read_text(encoding="utf-8").strip())
    except UnicodeDecodeError:
        final_valid = False
    tuple_valid = (rollout.model, rollout.effort, rollout.sandbox) == (
        request.role.model, request.role.reasoning_effort, request.role.sandbox,
    )
    rollout_valid = (
        not rollout.ephemeral and rollout.completion == "task_complete" and tuple_valid
        and timestamps_are_sequential(rollout, request.previous_completed_at)
    )
    if child.exit_code != 0:
        return SessionOutcome.CHILD_FAILED
    if not final_valid:
        return SessionOutcome.FINAL_INVALID
    if not rollout_valid:
        return SessionOutcome.ROLLOUT_INVALID
    return SessionOutcome.SUCCESS
