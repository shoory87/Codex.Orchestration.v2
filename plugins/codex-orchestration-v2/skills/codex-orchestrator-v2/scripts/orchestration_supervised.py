"""Pure supervised orchestration transitions and dispatch selection."""

from __future__ import annotations

from typing import assert_never

from orchestration_config import RoleName
from orchestration_contract_models import (
    FinalReport,
    ImplementationPlan,
    InitialPlan,
    PlanStatus,
    ResearchScope,
    ReviewerResult,
    ReviewerVerdict,
    RunnerResearch,
    Stage,
    WorkerResult,
    WorkerStatus,
)
from orchestration_contracts import ContractError, FinalContext, parse_payload
from orchestration_prompts import (
    final_prompt,
    implementation_prompt,
    initial_prompt,
    research_prompt,
    reviewer_prompt,
    recovery_reviewer_prompt,
    recovery_worker_prompt,
    worker_prompt,
)
from orchestration_supervised_types import (
    ActiveState,
    AttemptNumber,
    Completed,
    DispatchSpec,
    FailureKind,
    FailureState,
    FinalReportPending,
    ImplementationPlanPending,
    InitialPlanPending,
    OrchestrationStage,
    OriginalTask,
    RawPayload,
    RecoveryRequired,
    ReviewerRecoveryPending,
    ResearchPending,
    ReviewerPending,
    SessionFailure,
    StageResult,
    SupervisedState,
    TerminalState,
    WorkerPending,
    WorkerRecoveryPending,
)


def start(original_task: str, research_scope: ResearchScope) -> InitialPlanPending:
    """Create a new immutable supervised run."""
    return InitialPlanPending(OriginalTask(original_task), research_scope)


def dispatch(state: ActiveState) -> DispatchSpec:
    """Build the sole permitted dispatch for an active state."""
    match state:
        case InitialPlanPending(original_task=task, research_scope=scope):
            return DispatchSpec(
                RoleName.DEEP_REASONER,
                OrchestrationStage.INITIAL_PLAN,
                AttemptNumber(1),
                Stage.INITIAL_PLAN,
                ("original_task", "research_scope"),
                initial_prompt(task, scope),
            )
        case ResearchPending(initial_plan=plan):
            return DispatchSpec(
                RoleName.RUNNER,
                OrchestrationStage.RESEARCH,
                AttemptNumber(1),
                Stage.RESEARCH,
                ("runner_brief", "research_scope"),
                research_prompt(plan.runner_brief, plan.research_scope),
            )
        case ImplementationPlanPending(initial_plan=initial, runner_research=research):
            return DispatchSpec(
                RoleName.DEEP_REASONER,
                OrchestrationStage.IMPLEMENTATION_PLAN,
                AttemptNumber(1),
                Stage.IMPLEMENTATION_PLAN,
                ("initial_plan", "runner_research"),
                implementation_prompt(initial, research),
            )
        case WorkerPending(implementation_plan=plan):
            return DispatchSpec(
                RoleName.WORKER,
                OrchestrationStage.WORKER_ATTEMPT_1,
                AttemptNumber(1),
                Stage.WORKER_RESULT,
                ("worker_brief",),
                worker_prompt(plan.worker_brief),
            )
        case ReviewerPending(implementation_plan=plan, worker_result=worker):
            return DispatchSpec(
                RoleName.REVIEWER,
                OrchestrationStage.REVIEWER_ATTEMPT_1,
                AttemptNumber(1),
                Stage.REVIEWER_RESULT,
                ("review_brief", "worker_result"),
                reviewer_prompt(plan.review_brief, worker),
            )
        case WorkerRecoveryPending(implementation_plan=plan, latest_reviewer=reviewer):
            return DispatchSpec(
                RoleName.WORKER,
                OrchestrationStage.WORKER_ATTEMPT_2,
                AttemptNumber(2),
                Stage.WORKER_RESULT,
                ("worker_brief", "required_fixes"),
                recovery_worker_prompt(plan.worker_brief, reviewer.required_fixes),
            )
        case ReviewerRecoveryPending(implementation_plan=plan, worker_result=worker):
            return DispatchSpec(
                RoleName.REVIEWER,
                OrchestrationStage.REVIEWER_ATTEMPT_2,
                AttemptNumber(2),
                Stage.REVIEWER_RESULT,
                ("review_brief", "worker_result"),
                recovery_reviewer_prompt(plan.review_brief, worker),
            )
        case FinalReportPending(
            implementation_plan=plan,
            latest_worker=worker,
            latest_reviewer=reviewer,
        ):
            return DispatchSpec(
                RoleName.DEEP_REASONER,
                OrchestrationStage.FINAL_REPORT,
                AttemptNumber(1),
                Stage.FINAL_REPORT,
                ("implementation_plan", "latest_worker", "latest_reviewer"),
                final_prompt(plan, worker, reviewer),
            )
        case unreachable:
            assert_never(unreachable)


def next_dispatch(state: SupervisedState) -> DispatchSpec | None:
    """Return the next dispatch, or none for every terminal state."""
    match state:
        case (
            InitialPlanPending()
            | ResearchPending()
            | ImplementationPlanPending()
            | WorkerPending()
            | ReviewerPending()
            | WorkerRecoveryPending()
            | ReviewerRecoveryPending()
            | FinalReportPending()
        ) as active:
            return dispatch(active)
        case Completed() | RecoveryRequired() | FailureState():
            return None
        case unreachable:
            assert_never(unreachable)


def advance(state: ActiveState, result: StageResult) -> SupervisedState:
    """Validate one result and produce a new state without mutating its input."""
    spec = dispatch(state)
    match result:
        case SessionFailure(outcome=outcome, detail=detail):
            return FailureState(spec.stage, FailureKind.SESSION_FAILURE, f"{outcome.value}: {detail}")
        case RawPayload(content=content):
            try:
                payload = parse_payload(content, spec.output_stage, _final_context(state))
            except ContractError as error:
                return FailureState(spec.stage, FailureKind.MALFORMED_PAYLOAD, str(error))
        case unreachable:
            assert_never(unreachable)
    match state, payload:
        case InitialPlanPending(research_scope=scope), InitialPlan(research_scope=actual) as plan if actual is scope:
            return ResearchPending(plan)
        case InitialPlanPending(), InitialPlan():
            return FailureState(spec.stage, FailureKind.SCOPE_MISMATCH, "initial plan changed research scope")
        case ResearchPending(initial_plan=initial), RunnerResearch(status=PlanStatus.COMPLETED) as research:
            return ImplementationPlanPending(initial, research)
        case ResearchPending(), RunnerResearch(status=PlanStatus.BLOCKED):
            return FailureState(spec.stage, FailureKind.BLOCKED, "research blocked")
        case ImplementationPlanPending(), ImplementationPlan(status=PlanStatus.COMPLETED) as plan:
            return WorkerPending(plan)
        case ImplementationPlanPending(), ImplementationPlan(status=PlanStatus.BLOCKED):
            return FailureState(spec.stage, FailureKind.BLOCKED, "implementation plan blocked")
        case WorkerPending(implementation_plan=plan), WorkerResult(status=WorkerStatus.COMPLETED) as worker:
            return ReviewerPending(plan, worker)
        case WorkerPending(), WorkerResult(status=WorkerStatus.BLOCKED):
            return FailureState(spec.stage, FailureKind.BLOCKED, "worker blocked")
        case WorkerPending(), WorkerResult(status=WorkerStatus.FAILED):
            return FailureState(spec.stage, FailureKind.FAILED, "worker failed")
        case WorkerRecoveryPending(implementation_plan=plan), WorkerResult(status=WorkerStatus.COMPLETED) as worker:
            return ReviewerRecoveryPending(plan, worker)
        case WorkerRecoveryPending(), WorkerResult(status=WorkerStatus.BLOCKED):
            return FailureState(spec.stage, FailureKind.BLOCKED, "recovery worker blocked")
        case WorkerRecoveryPending(), WorkerResult(status=WorkerStatus.FAILED):
            return FailureState(spec.stage, FailureKind.FAILED, "recovery worker failed")
        case ReviewerPending(
            implementation_plan=plan,
            worker_result=worker,
        ), ReviewerResult(verdict=ReviewerVerdict.APPROVED) as reviewer:
            return FinalReportPending(plan, worker, reviewer)
        case ReviewerPending(
            implementation_plan=plan,
            worker_result=worker,
        ), ReviewerResult(verdict=ReviewerVerdict.CHANGES_REQUIRED) as reviewer:
            return RecoveryRequired(plan, worker, reviewer)
        case ReviewerRecoveryPending(
            implementation_plan=plan,
            worker_result=worker,
        ), ReviewerResult(verdict=ReviewerVerdict.APPROVED) as reviewer:
            return FinalReportPending(plan, worker, reviewer)
        case ReviewerRecoveryPending(), ReviewerResult(verdict=ReviewerVerdict.CHANGES_REQUIRED):
            return FailureState(
                spec.stage,
                FailureKind.RECOVERY_EXHAUSTED,
                "reviewer rejected the only correction attempt",
            )
        case FinalReportPending(), FinalReport(status=PlanStatus.COMPLETED) as report:
            return Completed(report)
        case FinalReportPending(), FinalReport(status=PlanStatus.BLOCKED):
            return FailureState(spec.stage, FailureKind.BLOCKED, "final report blocked")
        case unreachable:
            assert_never(unreachable)


def _final_context(state: ActiveState) -> FinalContext | None:
    match state:
        case FinalReportPending(latest_reviewer=reviewer):
            return FinalContext(reviewer)
        case (
            InitialPlanPending()
            | ResearchPending()
            | ImplementationPlanPending()
            | WorkerPending()
            | ReviewerPending()
            | WorkerRecoveryPending()
            | ReviewerRecoveryPending()
        ):
            return None
        case unreachable:
            assert_never(unreachable)


def recover(state: RecoveryRequired) -> WorkerRecoveryPending:
    """Begin the sole correction cycle from an explicit recovery signal."""
    return WorkerRecoveryPending(
        state.implementation_plan,
        state.latest_worker,
        state.latest_reviewer,
    )


__all__ = [
    "ActiveState", "DispatchSpec", "Completed", "FailureKind", "FailureState",
    "FinalReportPending", "ImplementationPlanPending", "InitialPlanPending",
    "OrchestrationStage", "RawPayload", "RecoveryRequired", "ResearchPending",
    "ReviewerPending", "SessionFailure", "SupervisedState", "WorkerPending",
    "WorkerRecoveryPending", "ReviewerRecoveryPending", "advance", "dispatch", "next_dispatch", "recover", "start",
]
