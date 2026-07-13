"""Subprocess-only invocation semantics for Python legacy compatibility."""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

from orchestration_session_types import (
    ArtifactPath,
    SessionEvidence,
    SessionInvocationError,
    SessionOutcome,
    SessionRequest,
    SessionResult,
)


def _arguments(request: SessionRequest, final: Path) -> tuple[str, ...]:
    return (
        request.codex_executable.command,
        *request.codex_executable.prefix,
        "exec",
        "--cd",
        str(request.workspace),
        "--strict-config",
        "--color",
        "never",
        "--json",
        "--model",
        request.role.model,
        "--sandbox",
        request.role.sandbox,
        "-c",
        f'model_reasoning_effort="{request.role.reasoning_effort}"',
        "--output-last-message",
        str(final),
        "-",
    )


def _terminate(process: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        subprocess.run(
            ("taskkill", "/PID", str(process.pid), "/T", "/F"),
            capture_output=True,
            check=False,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
    if process.poll() is None:
        process.kill()


def invoke_python_legacy(request: SessionRequest) -> SessionResult:
    """Invoke a child using only the original Python legacy success contract."""
    if request.codex_executable.windows_batch is not None:
        raise SessionInvocationError(
            request.codex_executable.command,
            "batch launchers must be resolved before invocation",
        )
    output = Path(request.output_directory)
    output.mkdir(parents=True, exist_ok=True)
    events = output / "events.jsonl"
    diagnostics = output / "diagnostics.log"
    final = output / "final.txt"
    prompt = f"Act only as {request.role.name.value}.\n\nOriginal task:\n{request.task}\n"
    windows = os.name == "nt"
    try:
        with subprocess.Popen(
            _arguments(request, final),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="strict",
            cwd=request.workspace,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0,
            start_new_session=not windows,
        ) as process:
            try:
                stdout, stderr = process.communicate(prompt, timeout=request.timeout_seconds)
                timed_out = False
            except subprocess.TimeoutExpired:
                _terminate(process)
                stdout, stderr = process.communicate()
                timed_out = True
            exit_code = process.returncode
    except OSError as error:
        raise SessionInvocationError(
            command=request.codex_executable.command,
            reason=str(error),
        ) from error
    events.write_text(stdout, encoding="utf-8")
    diagnostics.write_text(stderr, encoding="utf-8")
    outcome = (
        SessionOutcome.PROCESS_TIMEOUT
        if timed_out
        else SessionOutcome.SUCCESS if exit_code == 0 else SessionOutcome.CHILD_FAILED
    )
    return SessionResult(
        role=request.role,
        outcome=outcome,
        valid=outcome is SessionOutcome.SUCCESS,
        exit_code=exit_code,
        evidence=SessionEvidence(
            thread_id=None,
            model=request.role.model,
            reasoning_effort=request.role.reasoning_effort,
            sandbox=request.role.sandbox,
            completion="",
            events=ArtifactPath(events),
            diagnostics=ArtifactPath(diagnostics),
            final=ArtifactPath(final),
            source_rollout=None,
            started_at="",
            completed_at="",
            output_schema=None,
        ),
    )
