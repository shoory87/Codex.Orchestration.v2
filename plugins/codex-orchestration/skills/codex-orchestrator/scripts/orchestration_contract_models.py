from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import NewType, TypeAlias


RelativePath = NewType("RelativePath", str)
GitReference = NewType("GitReference", str)
CommandReference = NewType("CommandReference", str)
JsonPath = NewType("JsonPath", str)
JsonValue: TypeAlias = (
    None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
)


@unique
class Stage(StrEnum):
    INITIAL_PLAN = "initial_plan"
    RESEARCH = "research"
    IMPLEMENTATION_PLAN = "implementation_plan"
    WORKER_RESULT = "worker_result"
    REVIEWER_RESULT = "reviewer_result"
    FINAL_REPORT = "final_report"


@unique
class PlanStatus(StrEnum):
    COMPLETED = "completed"
    BLOCKED = "blocked"


@unique
class WorkerStatus(StrEnum):
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"


@unique
class ReviewerVerdict(StrEnum):
    APPROVED = "approved"
    CHANGES_REQUIRED = "changes_required"


@unique
class EvidenceKind(StrEnum):
    FILE = "file"
    GIT = "git"
    COMMAND = "command"


@unique
class Confidence(StrEnum):
    VERIFIED = "verified"
    REPORTED = "reported"


@unique
class ResearchScope(StrEnum):
    LOCAL = "local"
    WEB = "web"


@unique
class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@unique
class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass(frozen=True, slots=True)
class RunnerBrief:
    questions: tuple[str, ...]
    requested_evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class InitialPlan:
    objective: str
    exclusions: tuple[str, ...]
    success_criteria: tuple[str, ...]
    research_questions: tuple[str, ...]
    risks: tuple[str, ...]
    research_scope: ResearchScope
    runner_brief: RunnerBrief


@dataclass(frozen=True, slots=True)
class Evidence:
    kind: EvidenceKind
    reference: RelativePath | GitReference | CommandReference


@dataclass(frozen=True, slots=True)
class Fact:
    claim: str
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True, slots=True)
class ProposedCommand:
    command: str
    purpose: str
    risk: RiskLevel


@dataclass(frozen=True, slots=True)
class RunnerResearch:
    status: PlanStatus
    facts: tuple[Fact, ...]
    proposed_commands: tuple[ProposedCommand, ...]
    uncertainties: tuple[str, ...]
    risks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AcceptedFact:
    claim: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PlanStep:
    id: str
    description: str
    paths: tuple[RelativePath, ...]


@dataclass(frozen=True, slots=True)
class WorkerBrief:
    objective: str
    steps: tuple[PlanStep, ...]
    scope_paths: tuple[RelativePath, ...]
    validation_commands: tuple[str, ...]
    stop_conditions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReviewBrief:
    success_criteria: tuple[str, ...]
    risk_focus: tuple[str, ...]
    required_validation: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ImplementationPlan:
    status: PlanStatus
    accepted_facts: tuple[AcceptedFact, ...]
    uncertainties: tuple[str, ...]
    risks: tuple[str, ...]
    worker_brief: WorkerBrief
    review_brief: ReviewBrief


@dataclass(frozen=True, slots=True)
class CommandResult:
    command: str
    exit_code: int
    summary: str


@dataclass(frozen=True, slots=True)
class WorkerResult:
    status: WorkerStatus
    summary: str
    changed_files: tuple[RelativePath, ...]
    command_results: tuple[CommandResult, ...]
    remaining_risks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Severity
    path: RelativePath | None
    message: str


@dataclass(frozen=True, slots=True)
class VerifiedEvidence:
    claim: str
    source: str


@dataclass(frozen=True, slots=True)
class ReviewerResult:
    verdict: ReviewerVerdict
    summary: str
    findings: tuple[Finding, ...]
    required_fixes: tuple[str, ...]
    validation_gaps: tuple[str, ...]
    verified_evidence: tuple[VerifiedEvidence, ...]


@dataclass(frozen=True, slots=True)
class VerificationEvidence:
    claim: str
    source_artifact: RelativePath
    confidence: Confidence


@dataclass(frozen=True, slots=True)
class FinalReport:
    status: PlanStatus
    user_summary: str
    changed_files: tuple[RelativePath, ...]
    verification_evidence: tuple[VerificationEvidence, ...]
    risks: tuple[str, ...]
    next_actions: tuple[str, ...]


Payload: TypeAlias = (
    InitialPlan
    | RunnerResearch
    | ImplementationPlan
    | WorkerResult
    | ReviewerResult
    | FinalReport
)
