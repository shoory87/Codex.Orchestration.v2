"""Immutable public types for top-level Codex sessions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from pathlib import Path
from typing import NewType

from orchestration_config import RoleConfig


WorkspacePath = NewType("WorkspacePath", Path)
OutputDirectory = NewType("OutputDirectory", Path)
SchemaPath = NewType("SchemaPath", Path)
StageName = NewType("StageName", str)
TaskText = NewType("TaskText", str)
StageContext = NewType("StageContext", str)
TimestampText = NewType("TimestampText", str)
ThreadId = NewType("ThreadId", str)
ArtifactPath = NewType("ArtifactPath", Path)


class SessionOutcome(StrEnum):
    """Stable terminal classification for one session attempt."""

    SUCCESS = "success"
    CHILD_FAILED = "child_failed"
    STDOUT_INVALID = "stdout_invalid"
    FINAL_INVALID = "final_invalid"
    ROLLOUT_INVALID = "rollout_invalid"
    PROCESS_TIMEOUT = "process_timeout"


class PromptProfile(StrEnum):
    """Prompt serialization selected by a route compatibility contract."""

    CANONICAL = "canonical"
    POWERSHELL_LEGACY = "powershell-legacy"


@dataclass(frozen=True, slots=True)
class CodexExecutable:
    """Executable command plus an optional deterministic launcher prefix."""

    command: str
    prefix: tuple[str, ...]
    windows_batch: str | None = None


@dataclass(frozen=True, slots=True)
class SessionRequest:
    """All inputs needed to invoke one top-level role session."""

    workspace: WorkspacePath
    output_directory: OutputDirectory
    role: RoleConfig
    stage: StageName
    task: TaskText
    context: StageContext
    codex_executable: CodexExecutable
    output_schema: SchemaPath | None = None
    previous_completed_at: TimestampText | None = None
    timeout_seconds: float | None = None
    prompt_profile: PromptProfile = PromptProfile.CANONICAL

    def __post_init__(self) -> None:
        if self.timeout_seconds is not None and (
            not isfinite(self.timeout_seconds) or self.timeout_seconds <= 0
        ):
            raise SessionRequestError(reason="timeout_seconds must be positive")


@dataclass(frozen=True, slots=True)
class SessionEvidence:
    """Verified subprocess and persisted-rollout evidence."""

    thread_id: ThreadId | None
    model: str
    reasoning_effort: str
    sandbox: str
    completion: str
    events: ArtifactPath
    diagnostics: ArtifactPath
    final: ArtifactPath
    source_rollout: ArtifactPath | None
    started_at: str
    completed_at: str
    output_schema: SchemaPath | None


@dataclass(frozen=True, slots=True)
class SessionResult:
    """Terminal result for one role session."""

    role: RoleConfig
    outcome: SessionOutcome
    valid: bool
    exit_code: int
    evidence: SessionEvidence


@dataclass(frozen=True, slots=True)
class SessionRequestError(Exception):
    """A typed request value violates the session boundary."""

    reason: str

    def __str__(self) -> str:
        return f"invalid session request: {self.reason}"


@dataclass(frozen=True, slots=True)
class SessionInvocationError(Exception):
    """The Codex process could not be started."""

    command: str
    reason: str

    def __str__(self) -> str:
        return f"cannot start Codex executable {self.command!r}: {self.reason}"


@dataclass(frozen=True, slots=True)
class SessionStdoutError(Exception):
    """Codex stdout is not one unambiguous JSONL session stream."""

    reason: str

    def __str__(self) -> str:
        return f"invalid Codex JSONL stdout: {self.reason}"


@dataclass(frozen=True, slots=True)
class SessionRolloutError(Exception):
    """Fresh persisted rollout evidence is malformed or ambiguous."""

    reason: str

    def __str__(self) -> str:
        return f"invalid persisted rollout evidence: {self.reason}"
