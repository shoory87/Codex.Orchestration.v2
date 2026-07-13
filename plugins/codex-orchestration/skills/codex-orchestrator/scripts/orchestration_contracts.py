from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import assert_never

from orchestration_contract_models import (
    AcceptedFact,
    CommandResult,
    CommandReference,
    Confidence,
    Evidence,
    EvidenceKind,
    Fact,
    FinalReport,
    Finding,
    GitReference,
    ImplementationPlan,
    InitialPlan,
    JsonPath,
    JsonValue,
    Payload,
    PlanStep,
    PlanStatus,
    ProposedCommand,
    RelativePath,
    ResearchScope,
    ReviewBrief,
    ReviewerResult,
    ReviewerVerdict,
    RiskLevel,
    RunnerBrief,
    RunnerResearch,
    Stage,
    Severity,
    VerificationEvidence,
    VerifiedEvidence,
    WorkerBrief,
    WorkerResult,
    WorkerStatus,
)
from orchestration_schema_validation import ContractError, decode_json, load_schema, validate_schema


@dataclass(frozen=True, slots=True)
class FinalContext:
    latest_reviewer: ReviewerResult


def parse_payload(
    raw: str | bytes, expected_stage: Stage, final_context: FinalContext | None = None
) -> Payload:
    value = decode_json(raw)
    validate_schema(value, load_schema(expected_stage))
    payload = _payload(expected_stage, _mapping(value, JsonPath("$")))
    match payload:
        case WorkerResult() as worker:
            _validate_worker(worker)
        case ReviewerResult() as reviewer:
            _validate_reviewer(reviewer)
        case FinalReport() as report:
            _validate_final(report, final_context)
        case InitialPlan() | RunnerResearch() | ImplementationPlan():
            pass
        case unreachable:
            assert_never(unreachable)
    return payload


def _payload(stage: Stage, data: dict[str, JsonValue]) -> Payload:
    match stage:
        case Stage.INITIAL_PLAN:
            brief = _mapping(data["runner_brief"], JsonPath("$.runner_brief"))
            return InitialPlan(
                _text(data["objective"]), _texts(data["exclusions"]),
                _texts(data["success_criteria"]), _texts(data["research_questions"]),
                _texts(data["risks"]), ResearchScope(_text(data["research_scope"])),
                RunnerBrief(_texts(brief["questions"]), _texts(brief["requested_evidence"])),
            )
        case Stage.RESEARCH:
            return _research(data)
        case Stage.IMPLEMENTATION_PLAN:
            return _implementation_plan(data)
        case Stage.WORKER_RESULT:
            return _worker(data)
        case Stage.REVIEWER_RESULT:
            return _reviewer(data)
        case Stage.FINAL_REPORT:
            return _final(data)
        case unreachable:
            assert_never(unreachable)


def _research(data: dict[str, JsonValue]) -> RunnerResearch:
    facts: list[Fact] = []
    for item in _mappings(data["facts"]):
        evidence = tuple(
            Evidence(EvidenceKind(_text(entry["kind"])), _evidence_reference(entry))
            for entry in _mappings(item["evidence"])
        )
        facts.append(Fact(_text(item["claim"]), evidence))
    commands = tuple(
        ProposedCommand(_text(item["command"]), _text(item["purpose"]), RiskLevel(_text(item["risk"])))
        for item in _mappings(data["proposed_commands"])
    )
    return RunnerResearch(
        PlanStatus(_text(data["status"])), tuple(facts), commands,
        _texts(data["uncertainties"]), _texts(data["risks"]),
    )


def _implementation_plan(data: dict[str, JsonValue]) -> ImplementationPlan:
    facts = tuple(
        AcceptedFact(_text(item["claim"]), _texts(item["evidence_refs"]))
        for item in _mappings(data["accepted_facts"])
    )
    worker_data = _mapping(data["worker_brief"], JsonPath("$.worker_brief"))
    steps = tuple(
        PlanStep(
            _text(item["id"]), _text(item["description"]),
            _paths(item["paths"], JsonPath("$.worker_brief.steps.paths")),
        )
        for item in _mappings(worker_data["steps"])
    )
    worker = WorkerBrief(
        _text(worker_data["objective"]), steps,
        _paths(worker_data["scope_paths"], JsonPath("$.worker_brief.scope_paths")),
        _texts(worker_data["validation_commands"]), _texts(worker_data["stop_conditions"]),
    )
    review_data = _mapping(data["review_brief"], JsonPath("$.review_brief"))
    review = ReviewBrief(
        _texts(review_data["success_criteria"]), _texts(review_data["risk_focus"]),
        _texts(review_data["required_validation"]),
    )
    return ImplementationPlan(
        PlanStatus(_text(data["status"])), facts, _texts(data["uncertainties"]),
        _texts(data["risks"]), worker, review,
    )


def _worker(data: dict[str, JsonValue]) -> WorkerResult:
    results = tuple(
        CommandResult(_text(item["command"]), _integer(item["exit_code"]), _text(item["summary"]))
        for item in _mappings(data["command_results"])
    )
    return WorkerResult(
        WorkerStatus(_text(data["status"])), _text(data["summary"]),
        _paths(data["changed_files"], JsonPath("$.changed_files")), results,
        _texts(data["remaining_risks"]),
    )


def _reviewer(data: dict[str, JsonValue]) -> ReviewerResult:
    findings = tuple(
        Finding(
            Severity(_text(item["severity"])),
            None if item["path"] is None else _path(_text(item["path"]), JsonPath("$.findings.path")),
            _text(item["message"]),
        )
        for item in _mappings(data["findings"])
    )
    evidence = tuple(
        VerifiedEvidence(_text(item["claim"]), _text(item["source"]))
        for item in _mappings(data["verified_evidence"])
    )
    return ReviewerResult(
        ReviewerVerdict(_text(data["verdict"])), _text(data["summary"]), findings,
        _texts(data["required_fixes"]), _texts(data["validation_gaps"]), evidence,
    )


def _final(data: dict[str, JsonValue]) -> FinalReport:
    evidence = tuple(
        VerificationEvidence(
            _text(item["claim"]),
            _path(
                _text(item["source_artifact"]),
                JsonPath(f"$.verification_evidence[{index}].source_artifact"),
            ),
            Confidence(_text(item["confidence"])),
        )
        for index, item in enumerate(_mappings(data["verification_evidence"]))
    )
    return FinalReport(
        PlanStatus(_text(data["status"])), _text(data["user_summary"]),
        _paths(data["changed_files"], JsonPath("$.changed_files")), evidence,
        _texts(data["risks"]), _texts(data["next_actions"]),
    )


def _validate_worker(worker: WorkerResult) -> None:
    if worker.status is WorkerStatus.COMPLETED and not worker.changed_files:
        raise ContractError("completed_evidence", JsonPath("$.changed_files"), "completed worker changed no files")
    if worker.status is WorkerStatus.COMPLETED and not worker.command_results:
        raise ContractError("completed_evidence", JsonPath("$.command_results"), "completed worker ran no commands")


def _validate_reviewer(reviewer: ReviewerResult) -> None:
    match reviewer.verdict:
        case ReviewerVerdict.APPROVED:
            if reviewer.required_fixes:
                raise ContractError("verdict_consistency", JsonPath("$.required_fixes"), "approved requires no fixes")
            if any(finding.severity in (Severity.CRITICAL, Severity.HIGH) for finding in reviewer.findings):
                raise ContractError(
                    "verdict_consistency", JsonPath("$.findings"),
                    "approved cannot contain critical or high findings",
                )
        case ReviewerVerdict.CHANGES_REQUIRED:
            if not reviewer.required_fixes:
                raise ContractError("verdict_consistency", JsonPath("$.required_fixes"), "changes require fixes")
        case unreachable:
            assert_never(unreachable)


def _validate_final(report: FinalReport, context: FinalContext | None) -> None:
    if report.status is PlanStatus.COMPLETED and context is None:
        raise ContractError("review_context", JsonPath("$.status"), "completed final requires latest reviewer")
    if context is None:
        return
    if report.status is PlanStatus.COMPLETED and context.latest_reviewer.verdict is not ReviewerVerdict.APPROVED:
        raise ContractError("review_not_approved", JsonPath("$.status"), "latest reviewer did not approve")
    verified_claims = {item.claim for item in context.latest_reviewer.verified_evidence}
    for index, evidence in enumerate(report.verification_evidence):
        if evidence.confidence is Confidence.VERIFIED and evidence.claim not in verified_claims:
            path = JsonPath(f"$.verification_evidence[{index}].confidence")
            raise ContractError("evidence_upgrade", path, "reviewer did not verify this claim")


def _evidence_reference(item: dict[str, JsonValue]) -> RelativePath | GitReference | CommandReference:
    kind = EvidenceKind(_text(item["kind"]))
    reference = _text(item["reference"])
    match kind:
        case EvidenceKind.FILE:
            return _path(reference, JsonPath("$.facts.evidence.reference"))
        case EvidenceKind.GIT:
            return GitReference(reference)
        case EvidenceKind.COMMAND:
            return CommandReference(reference)
        case unreachable:
            assert_never(unreachable)


def _path(raw: str, path: JsonPath) -> RelativePath:
    candidate = PurePosixPath(raw)
    invalid = (
        candidate.is_absolute() or raw in {"", "."} or "\\" in raw or ":" in candidate.parts[0]
        or ".." in candidate.parts or candidate.as_posix() != raw
    )
    if invalid:
        raise ContractError("relative_path", path, "path must be normalized and workspace-relative")
    return RelativePath(raw)


def _paths(value: JsonValue, path: JsonPath) -> tuple[RelativePath, ...]:
    return tuple(_path(item, JsonPath(f"{path}[{index}]")) for index, item in enumerate(_texts(value)))


def _mappings(value: JsonValue) -> tuple[dict[str, JsonValue], ...]:
    return tuple(_mapping(item, JsonPath("$")) for item in _sequence(value))


def _texts(value: JsonValue) -> tuple[str, ...]:
    return tuple(_text(item) for item in _sequence(value))


def _mapping(value: JsonValue, path: JsonPath) -> dict[str, JsonValue]:
    if isinstance(value, dict):
        return value
    raise ContractError("type", path, "expected object")


def _sequence(value: JsonValue) -> list[JsonValue]:
    if isinstance(value, list):
        return value
    raise ContractError("type", JsonPath("$"), "expected array")


def _text(value: JsonValue) -> str:
    if isinstance(value, str):
        return value
    raise ContractError("type", JsonPath("$"), "expected string")


def _integer(value: JsonValue) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise ContractError("type", JsonPath("$"), "expected integer")


__all__ = ["ContractError", "FinalContext", "Stage", "parse_payload"]
