"""Codex subprocess prompt, argv, and stdout protocol."""

from __future__ import annotations

import json
import os
import signal
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never

from orchestration_session_types import (
    SessionRequest,
    SessionStdoutError,
    ThreadId,
    PromptProfile,
)


@dataclass(frozen=True, slots=True)
class ProcessPaths:
    workspace: Path
    events: Path
    diagnostics: Path
    final: Path
    schema: Path | None


@dataclass(frozen=True, slots=True)
class ProcessInvocation:
    request: SessionRequest
    paths: ProcessPaths
    environment: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class ProcessExecution:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool


def run_process(invocation: ProcessInvocation) -> ProcessExecution:
    """Run Codex, optionally timing out and killing its complete process tree."""
    windows = os.name == "nt"
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0
    with subprocess.Popen(
        build_arguments(invocation.request, invocation.paths),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="strict",
        cwd=invocation.paths.workspace,
        env=invocation.environment,
        creationflags=creationflags,
        start_new_session=not windows,
    ) as process:
        try:
            stdout, stderr = process.communicate(
                build_prompt(invocation.request),
                timeout=invocation.request.timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            _terminate_process_tree(process)
            stdout, stderr = process.communicate()
            return ProcessExecution(process.returncode, stdout, stderr, True)
        return ProcessExecution(process.returncode, stdout, stderr, False)


def _terminate_process_tree(process: subprocess.Popen[str]) -> None:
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


def build_arguments(request: SessionRequest, paths: ProcessPaths) -> list[str] | str:
    """Build the exact strict-config Codex exec argv."""
    arguments = [
        request.codex_executable.command,
        *request.codex_executable.prefix,
        "exec", "--cd", str(paths.workspace), "--skip-git-repo-check", "--json",
        "--strict-config", "--color", "never", "--model", request.role.model,
        "--sandbox", request.role.sandbox, "-c",
        f'model_reasoning_effort="{request.role.reasoning_effort}"',
    ]
    if paths.schema is not None:
        arguments.extend(("--output-schema", str(paths.schema)))
    arguments.extend(("--output-last-message", str(paths.final), "-"))
    if request.codex_executable.windows_batch is not None:
        batch = subprocess.list2cmdline([request.codex_executable.windows_batch])
        if not batch.startswith('"'):
            batch = f'"{batch}"'
        child = " ".join((batch, subprocess.list2cmdline(arguments[1:])))
        launcher = subprocess.list2cmdline(
            [request.codex_executable.command, "/d", "/s", "/c"]
        )
        return f'{launcher} "{child}"'
    return arguments


def build_prompt(request: SessionRequest) -> str:
    """Compose immutable role instructions with bounded stage input."""
    context = str(request.context) if str(request.context).strip() else "None."
    match request.prompt_profile:
        case PromptProfile.CANONICAL:
            return "\n".join(
                (
                    "Do not spawn or use subagents. Act only as the requested role.",
                    request.role.developer_instructions,
                    "",
                    f"Stage: {request.stage}",
                    "Stage task:", str(request.task), "", "Stage context:", context,
                )
            )
        case PromptProfile.POWERSHELL_LEGACY:
            return "\n".join(
                (
                    "Do not spawn or use subagents. Act only as the requested role.",
                    request.role.developer_instructions,
                    "",
                    "Original task:", str(request.task), "", "Upstream context:", context,
                )
            ) + "\n"
        case unreachable:
            assert_never(unreachable)


def stdout_thread(stdout: str) -> ThreadId:
    """Parse pure JSONL stdout and require one unambiguous thread ID."""
    threads: list[str] = []
    event_count = 0
    for line in stdout.splitlines():
        if not line.strip():
            continue
        event_count += 1
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            raise SessionStdoutError(reason=f"malformed line: {error}") from error
        if isinstance(event, dict) and event.get("type") == "thread.started":
            candidate = event.get("thread_id")
            if isinstance(candidate, str) and candidate.strip():
                threads.append(candidate)
    if event_count == 0 or len(threads) != 1:
        raise SessionStdoutError(reason="expected exactly one thread.started ID")
    return ThreadId(threads[0])
