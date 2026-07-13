"""Immutable request, result, and progress types for the supervised controller."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from orchestration_config import RoleCatalog
from orchestration_contract_models import ResearchScope
from orchestration_provenance import StoredArtifact
from orchestration_session_types import CodexExecutable, TimestampText
from orchestration_supervised import OrchestrationStage, SupervisedState


EXIT_SUCCESS: Final = 0
EXIT_SESSION: Final = 10
EXIT_PAYLOAD: Final = 11
EXIT_SAFETY: Final = 12
EXIT_ADJUDICATION: Final = 13
EXIT_INTERNAL: Final = 70


@dataclass(frozen=True, slots=True)
class OrchestrationRequest:
    workspace: Path
    output_directory: Path
    task: str
    research_scope: ResearchScope
    roles: RoleCatalog
    codex_executable: CodexExecutable
    timeout_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class DispatchRecord:
    dispatch_id: str
    role: str
    stage: str
    attempt: int
    artifact: str


@dataclass(frozen=True, slots=True)
class ControllerResult:
    success: bool
    exit_code: int
    dispatches: tuple[DispatchRecord, ...]
    output_directory: Path
    final_path: Path
    manifest_path: Path
    failure: str


@dataclass(frozen=True, slots=True)
class ControllerProgress:
    machine: SupervisedState
    records: tuple[DispatchRecord, ...]
    by_stage: dict[OrchestrationStage, StoredArtifact]
    previous_completed_at: TimestampText | None
