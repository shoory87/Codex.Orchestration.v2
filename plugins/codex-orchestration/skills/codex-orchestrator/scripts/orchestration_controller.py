"""Bounded supervised controller over the pure state machine and session invoker."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Final, assert_never

from orchestration_contract_models import JsonValue
from orchestration_controller_types import (
    ControllerProgress,
    ControllerResult,
    DispatchRecord,
    EXIT_ADJUDICATION,
    EXIT_INTERNAL,
    EXIT_PAYLOAD,
    EXIT_SAFETY,
    EXIT_SESSION,
    EXIT_SUCCESS,
    OrchestrationRequest,
)
from orchestration_contracts import ContractError, FinalContext, parse_payload
from orchestration_provenance import (
    ArtifactEnvelope,
    InputArtifact,
    ProvenanceError,
    ProvenanceStore,
    StoredArtifact,
    canonical_json,
    payload_hash,
)
from orchestration_run_directory import (
    RunDirectoryError,
    exclusive_directory,
    exclusive_file,
    prepare_run_directory,
)
from orchestration_schema_validation import decode_json
from orchestration_session import invoke_role_session
from orchestration_session_types import (
    OutputDirectory,
    SchemaPath,
    SessionInvocationError,
    SessionRequest,
    StageContext,
    StageName,
    TaskText,
    TimestampText,
    WorkspacePath,
)
from orchestration_supervised import (
    ActiveState,
    Completed,
    FailureKind,
    FailureState,
    FinalReportPending,
    ImplementationPlanPending,
    InitialPlanPending,
    OrchestrationStage,
    RawPayload,
    RecoveryRequired,
    ResearchPending,
    ReviewerPending,
    ReviewerRecoveryPending,
    SupervisedState,
    advance,
    dispatch,
    recover,
    start,
    WorkerPending,
    WorkerRecoveryPending,
)
from orchestration_supervised_types import DispatchSpec


INTERNAL_FAILURE: Final = "internal controller failure"


def run_orchestration(request: OrchestrationRequest) -> ControllerResult:
    """Run exactly six stages or one bounded eight-stage correction route."""
    try:
        root = prepare_run_directory(request.workspace, request.output_directory)
    except RunDirectoryError as error:
        return _result(request.output_directory, EXIT_SAFETY, (), str(error))
    final_path = root / "final.txt"
    state = ControllerProgress(start(request.task, request.research_scope), (), {}, None)
    store: ProvenanceStore | None = None
    try:
        exclusive_file(final_path)
        store = ProvenanceStore(root)
        store.write_manifest(_manifest("running", 0, state.records, ""))
        while True:
            match state.machine:
                case Completed(final_report=report):
                    store.verify()
                    if final_path.read_bytes() != b"":
                        raise ProvenanceError(final_path, "aggregate final changed before adjudication")
                    _replace_text(final_path, canonical_json(_json(asdict(report))) + "\n")
                    store.write_manifest(_manifest("completed", EXIT_SUCCESS, state.records, ""))
                    return _result(root, EXIT_SUCCESS, state.records, "")
                case RecoveryRequired() as recovery:
                    state = ControllerProgress(
                        recover(recovery), state.records, state.by_stage, state.previous_completed_at
                    )
                case FailureState() as failure:
                    code = _failure_exit(failure)
                    _replace_text(final_path, "")
                    store.write_manifest(_manifest("failed", code, state.records, failure.detail))
                    return _result(root, code, state.records, failure.detail)
                case (InitialPlanPending() | ResearchPending() | ImplementationPlanPending()
                      | WorkerPending() | ReviewerPending() | WorkerRecoveryPending()
                      | ReviewerRecoveryPending() | FinalReportPending()) as active:
                    state = _dispatch_once(request, root, store, state, active)
                case unreachable:
                    assert_never(unreachable)
    except (ContractError, ProvenanceError) as error:
        _safe_blank(final_path)
        _terminal_manifest(store, EXIT_PAYLOAD, state.records, str(error))
        return _result(root, EXIT_PAYLOAD, state.records, str(error))
    except SessionInvocationError as error:
        _safe_blank(final_path)
        _terminal_manifest(store, EXIT_SESSION, state.records, str(error))
        return _result(root, EXIT_SESSION, state.records, str(error))
    except RunDirectoryError as error:
        _safe_blank(final_path)
        _terminal_manifest(store, EXIT_PAYLOAD, state.records, str(error))
        return _result(root, EXIT_PAYLOAD, state.records, str(error))
    except Exception:  # noqa: BROAD_EXCEPT_OK - public controller boundary redacts internal defects.
        _safe_blank(final_path)
        _terminal_manifest(store, EXIT_INTERNAL, state.records, INTERNAL_FAILURE)
        return _result(root, EXIT_INTERNAL, state.records, INTERNAL_FAILURE)


def _dispatch_once(
    request: OrchestrationRequest,
    root: Path,
    store: ProvenanceStore,
    state: ControllerProgress,
    active: ActiveState,
) -> ControllerProgress:
    store.verify()
    if (root / "final.txt").read_bytes() != b"":
        raise ProvenanceError(root / "final.txt", "aggregate final changed before adjudication")
    spec = dispatch(active)
    ordinal = len(state.records) + 1
    dispatch_id = f"dispatch-{ordinal:02d}"
    output = exclusive_directory(root / dispatch_id)
    session = invoke_role_session(
        SessionRequest(
            workspace=WorkspacePath(request.workspace),
            output_directory=OutputDirectory(output),
            role=request.roles.get(spec.role),
            stage=StageName(spec.stage.value),
            task=TaskText(spec.prompt),
            context=StageContext(""),
            codex_executable=request.codex_executable,
            output_schema=SchemaPath(_schema_path(spec)),
            previous_completed_at=state.previous_completed_at,
            timeout_seconds=request.timeout_seconds,
        )
    )
    if not session.valid:
        raise SessionInvocationError(request.codex_executable.command, session.outcome.value)
    raw = Path(session.evidence.final).read_bytes()
    payload = _validated_document(active, spec, raw)
    following = advance(active, RawPayload(raw))
    thread = session.evidence.thread_id
    if thread is None:
        raise SessionInvocationError(request.codex_executable.command, "valid session lacked thread ID")
    inputs = tuple(
        InputArtifact(item.relative_path, item.sha256)
        for item in _input_artifacts(spec.stage, state.by_stage)
    )
    envelope = ArtifactEnvelope(
        "orchestrated-v1", spec.stage.value, int(spec.attempt), dispatch_id,
        spec.role.value, str(thread), session.evidence.completed_at, inputs,
        payload_hash(payload), payload,
    )
    stored = store.persist(envelope, ordinal)
    records = (*state.records, DispatchRecord(
        dispatch_id, spec.role.value, spec.stage.value, int(spec.attempt), stored.relative_path
    ))
    stages = {**state.by_stage, spec.stage: stored}
    store.write_manifest(_manifest("running", 0, records, ""))
    return ControllerProgress(following, records, stages, TimestampText(session.evidence.completed_at))


def _validated_document(active: ActiveState, spec: DispatchSpec, raw: bytes) -> JsonValue:
    context = FinalContext(active.latest_reviewer) if isinstance(active, FinalReportPending) else None
    parse_payload(raw, spec.output_stage, context)
    return decode_json(raw)


def _input_artifacts(
    stage: OrchestrationStage,
    artifacts: dict[OrchestrationStage, StoredArtifact],
) -> tuple[StoredArtifact, ...]:
    match stage:
        case OrchestrationStage.INITIAL_PLAN:
            return ()
        case OrchestrationStage.RESEARCH:
            return (artifacts[OrchestrationStage.INITIAL_PLAN],)
        case OrchestrationStage.IMPLEMENTATION_PLAN:
            return (artifacts[OrchestrationStage.INITIAL_PLAN], artifacts[OrchestrationStage.RESEARCH])
        case OrchestrationStage.WORKER_ATTEMPT_1:
            return (artifacts[OrchestrationStage.IMPLEMENTATION_PLAN],)
        case OrchestrationStage.REVIEWER_ATTEMPT_1:
            return (artifacts[OrchestrationStage.IMPLEMENTATION_PLAN], artifacts[OrchestrationStage.WORKER_ATTEMPT_1])
        case OrchestrationStage.WORKER_ATTEMPT_2:
            return (artifacts[OrchestrationStage.IMPLEMENTATION_PLAN], artifacts[OrchestrationStage.REVIEWER_ATTEMPT_1])
        case OrchestrationStage.REVIEWER_ATTEMPT_2:
            return (artifacts[OrchestrationStage.IMPLEMENTATION_PLAN], artifacts[OrchestrationStage.WORKER_ATTEMPT_2])
        case OrchestrationStage.FINAL_REPORT:
            worker = artifacts.get(OrchestrationStage.WORKER_ATTEMPT_2) or artifacts[OrchestrationStage.WORKER_ATTEMPT_1]
            reviewer = artifacts.get(OrchestrationStage.REVIEWER_ATTEMPT_2) or artifacts[OrchestrationStage.REVIEWER_ATTEMPT_1]
            return (artifacts[OrchestrationStage.IMPLEMENTATION_PLAN], worker, reviewer)
        case unreachable:
            assert_never(unreachable)


def _schema_path(spec: DispatchSpec) -> Path:
    from orchestration_schema_validation import SCHEMA_DIRECTORY, SCHEMA_FILENAMES
    return (SCHEMA_DIRECTORY / SCHEMA_FILENAMES[spec.output_stage]).resolve(strict=True)


def _failure_exit(failure: FailureState) -> int:
    if failure.kind is FailureKind.RECOVERY_EXHAUSTED or failure.stage is OrchestrationStage.FINAL_REPORT:
        return EXIT_ADJUDICATION
    return EXIT_PAYLOAD


def _manifest(status: str, exit_code: int, records: tuple[DispatchRecord, ...], failure: str) -> JsonValue:
    return {"route_version": "orchestrated-v1", "status": status, "exit_code": exit_code,
            "dispatches": [_json(asdict(record)) for record in records], "failure": failure}


def _json(value: JsonValue) -> JsonValue:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _replace_text(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    exclusive_file(temporary, content)
    os.replace(temporary, path)


def _safe_blank(path: Path) -> None:
    try:
        _replace_text(path, "")
    except (OSError, FileExistsError):
        return


def _terminal_manifest(
    store: ProvenanceStore | None,
    code: int,
    records: tuple[DispatchRecord, ...],
    failure: str,
) -> None:
    if store is None:
        return
    try:
        store.write_terminal_manifest(_manifest("failed", code, records, failure))
    except ProvenanceError:
        return


def _result(root: Path, code: int, records: tuple[DispatchRecord, ...], failure: str) -> ControllerResult:
    return ControllerResult(code == 0, code, records, root, root / "final.txt", root / "run-manifest.json", failure)
