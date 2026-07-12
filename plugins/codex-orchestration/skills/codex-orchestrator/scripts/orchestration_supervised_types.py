"""Immutable types for the pure supervised orchestration state machine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import NewType, TypeAlias

from orchestration_config import RoleName
from orchestration_contract_models import (
    FinalReport,
    ImplementationPlan,
    InitialPlan,
    ResearchScope,
    ReviewerResult,
    RunnerResearch,
    Stage,
    WorkerResult,
)
from orchestration_session_types import SessionOutcome


OriginalTask = NewType("OriginalTask", str)
PromptText = NewType("PromptText", str)
AttemptNumber = NewType("AttemptNumber", int)


@unique
class OrchestrationStage(StrEnum):
    INITIAL_PLAN = "initial_plan"
    RESEARCH = "research"
    IMPLEMENTATION_PLAN = "implementation_plan"
    WORKER_ATTEMPT_1 = "worker_attempt_1"
    REVIEWER_ATTEMPT_1 = "reviewer_attempt_1"
    WORKER_ATTEMPT_2 = "worker_attempt_2"
    REVIEWER_ATTEMPT_2 = "reviewer_attempt_2"
    FINAL_REPORT = "final_report"


@unique
class FailureKind(StrEnum):
    MALFORMED_PAYLOAD = "malformed_payload"
    SCOPE_MISMATCH = "scope_mismatch"
    BLOCKED = "blocked"
    FAILED = "failed"
    SESSION_FAILURE = "session_failure"
    RECOVERY_EXHAUSTED = "recovery_exhausted"


@dataclass(frozen=True, slots=True)
class RawPayload:
    content: str | bytes


@dataclass(frozen=True, slots=True)
class SessionFailure:
    outcome: SessionOutcome
    detail: str


@dataclass(frozen=True, slots=True)
class DispatchSpec:
    role: RoleName
    stage: OrchestrationStage
    attempt: AttemptNumber
    output_stage: Stage
    input_keys: tuple[str, ...]
    prompt: PromptText


@dataclass(frozen=True, slots=True)
class InitialPlanPending:
    original_task: OriginalTask
    research_scope: ResearchScope


@dataclass(frozen=True, slots=True)
class ResearchPending:
    initial_plan: InitialPlan


@dataclass(frozen=True, slots=True)
class ImplementationPlanPending:
    initial_plan: InitialPlan
    runner_research: RunnerResearch


@dataclass(frozen=True, slots=True)
class WorkerPending:
    implementation_plan: ImplementationPlan


@dataclass(frozen=True, slots=True)
class ReviewerPending:
    implementation_plan: ImplementationPlan
    worker_result: WorkerResult


@dataclass(frozen=True, slots=True)
class FinalReportPending:
    implementation_plan: ImplementationPlan
    latest_worker: WorkerResult
    latest_reviewer: ReviewerResult


@dataclass(frozen=True, slots=True)
class Completed:
    final_report: FinalReport


@dataclass(frozen=True, slots=True)
class RecoveryRequired:
    implementation_plan: ImplementationPlan
    latest_worker: WorkerResult
    latest_reviewer: ReviewerResult


@dataclass(frozen=True, slots=True)
class WorkerRecoveryPending:
    implementation_plan: ImplementationPlan
    latest_worker: WorkerResult
    latest_reviewer: ReviewerResult


@dataclass(frozen=True, slots=True)
class ReviewerRecoveryPending:
    implementation_plan: ImplementationPlan
    worker_result: WorkerResult


@dataclass(frozen=True, slots=True)
class FailureState:
    stage: OrchestrationStage
    kind: FailureKind
    detail: str


ActiveState: TypeAlias = (
    InitialPlanPending
    | ResearchPending
    | ImplementationPlanPending
    | WorkerPending
    | ReviewerPending
    | WorkerRecoveryPending
    | ReviewerRecoveryPending
    | FinalReportPending
)
TerminalState: TypeAlias = Completed | RecoveryRequired | FailureState
SupervisedState: TypeAlias = ActiveState | TerminalState
StageResult: TypeAlias = RawPayload | SessionFailure
