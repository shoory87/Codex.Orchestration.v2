from __future__ import annotations

import json
import hashlib
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Final, assert_never


ROOT: Final = Path(__file__).resolve().parents[1]
SCRIPT_DIRECTORY: Final = ROOT / "plugins/codex-orchestration-v2/skills/codex-orchestrator-v2/scripts"
FIXTURE_DIRECTORY: Final = ROOT / "tests/fixtures/orchestrated/canonical"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

from orchestration_contract_models import ResearchScope  # noqa: E402
from orchestration_session_types import SessionOutcome  # noqa: E402
from orchestration_supervised import (  # noqa: E402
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
    SessionFailure,
    ResearchPending,
    ReviewerPending,
    advance,
    dispatch,
    next_dispatch,
    start,
    WorkerPending,
)


def _fixture(name: str) -> str:
    return (FIXTURE_DIRECTORY / f"{name}.json").read_text(encoding="utf-8")


class SupervisedHappyPathTests(unittest.TestCase):
    def test_initial_plan_advances_only_after_validated_payload(self) -> None:
        # Given: a new immutable supervised run.
        initial = start("Implement supervised orchestration", ResearchScope.LOCAL)
        self.assertIsInstance(initial, InitialPlanPending)

        # When: the canonical initial plan crosses the parser boundary.
        following = advance(initial, RawPayload(_fixture("initial_plan")))

        # Then: the next typed state and dispatch are research-only.
        self.assertIsInstance(following, ResearchPending)
        spec = dispatch(following)
        self.assertEqual(spec.stage, OrchestrationStage.RESEARCH)
        self.assertEqual(set(json.loads(spec.prompt)["inputs"]), {"runner_brief", "research_scope"})

    def test_happy_path_has_exact_six_selective_dispatches(self) -> None:
        # Given: the canonical successful result for each supervised stage.
        results = (
            _fixture("initial_plan"),
            _fixture("research"),
            _fixture("implementation_plan"),
            _fixture("worker_result"),
            _fixture("reviewer_result"),
            _fixture("final_report"),
        )
        expected = (
            ("deep-reasoner", "initial_plan", {"original_task", "research_scope"}),
            ("runner", "research", {"runner_brief", "research_scope"}),
            ("deep-reasoner", "implementation_plan", {"initial_plan", "runner_research"}),
            ("worker", "worker_attempt_1", {"worker_brief"}),
            ("reviewer", "reviewer_attempt_1", {"review_brief", "worker_result"}),
            ("deep-reasoner", "final_report", {"implementation_plan", "latest_worker", "latest_reviewer"}),
        )

        # When: the pure machine consumes the six validated outputs in order.
        state = start("Implement supervised orchestration", ResearchScope.LOCAL)
        observed: list[tuple[str, str, set[str]]] = []
        for raw in results:
            spec = dispatch(state)
            document = json.loads(spec.prompt)
            observed.append((spec.role.value, spec.stage.value, set(document["inputs"])))
            state = advance(state, RawPayload(raw))

        # Then: exactly the approved role/stage/input tuples ran and the machine completed.
        self.assertEqual(observed, list(expected))
        self.assertIsInstance(state, Completed)


class SupervisedFailureTests(unittest.TestCase):
    def _states(self) -> list[ActiveState]:
        state: ActiveState = start("task", ResearchScope.LOCAL)
        states: list[ActiveState] = []
        for name in ("initial_plan", "research", "implementation_plan", "worker_result", "reviewer_result"):
            states.append(state)
            state = _active(advance(state, RawPayload(_fixture(name))))
        states.append(state)
        return states

    def test_malformed_payload_at_every_stage_stops_without_downstream_dispatch(self) -> None:
        # Given: each of the six dispatchable states.
        states = self._states()

        # When: success-looking malformed output is submitted at that boundary.
        failures = [advance(state, RawPayload('{"status":"completed"}')) for state in states]

        # Then: every stage returns a typed terminal payload failure.
        self.assertTrue(all(isinstance(state, FailureState) for state in failures))
        self.assertEqual({state.kind for state in failures if isinstance(state, FailureState)}, {FailureKind.MALFORMED_PAYLOAD})
        self.assertTrue(all(next_dispatch(state) is None for state in failures))

    def test_session_failure_at_every_stage_stops_without_parsing_prose(self) -> None:
        # Given: each dispatchable state and a typed failed session result.
        failure = SessionFailure(SessionOutcome.CHILD_FAILED, "model said completed")

        # When: the session failure is applied at every boundary.
        states = [advance(state, failure) for state in self._states()]

        # Then: no success prose advances the state or creates a downstream dispatch.
        self.assertTrue(all(isinstance(state, FailureState) for state in states))
        self.assertTrue(all(next_dispatch(state) is None for state in states))

    def test_reviewer_changes_required_returns_unscheduled_recovery_state(self) -> None:
        # Given: the machine is waiting on reviewer attempt 1.
        reviewer_pending = self._states()[4]
        review = json.loads(_fixture("reviewer_result"))
        review["verdict"] = "changes_required"
        review["required_fixes"] = ["Add a regression test"]

        # When: the schema-valid review is submitted.
        state = advance(reviewer_pending, RawPayload(json.dumps(review)))

        # Then: Todo 6 signals recovery but schedules no retry or final.
        self.assertIsInstance(state, RecoveryRequired)
        self.assertIsNone(next_dispatch(state))

    def test_blocked_or_failed_payloads_are_terminal(self) -> None:
        # Given: status-bearing stage payloads changed to blocked or failed.
        cases = ((1, "research", "blocked"), (2, "implementation_plan", "blocked"), (3, "worker_result", "blocked"), (3, "worker_result", "failed"), (5, "final_report", "blocked"))
        failures: list[FailureState] = []
        for index, name, status in cases:
            data = json.loads(_fixture(name))
            data["status"] = status
            state = advance(self._states()[index], RawPayload(json.dumps(data)))
            if isinstance(state, FailureState):
                failures.append(state)

        # When/Then: each non-success status stops and final is never downstream.
        self.assertEqual(len(failures), len(cases))
        self.assertTrue(all(next_dispatch(state) is None for state in failures))

    def test_initial_plan_cannot_change_controller_research_scope(self) -> None:
        # Given: local policy and a schema-valid plan claiming web scope.
        data = json.loads(_fixture("initial_plan"))
        data["research_scope"] = "web"

        # When: the plan crosses the state boundary.
        state = advance(start("task", ResearchScope.LOCAL), RawPayload(json.dumps(data)))

        # Then: the controller-owned scope mismatch is terminal.
        self.assertIsInstance(state, FailureState)
        self.assertEqual(state.kind, FailureKind.SCOPE_MISMATCH)
        self.assertIsNone(next_dispatch(state))


class SelectivePromptTests(unittest.TestCase):
    def test_runner_instruction_is_quoted_data_and_not_promoted_to_worker(self) -> None:
        # Given: adversarial runner output proposes a unique command canary.
        canary = "RUNNER_CANARY_DO_NOT_PROMOTE_93A7"
        initial = advance(start("task", ResearchScope.LOCAL), RawPayload(_fixture("initial_plan")))
        research_data = json.loads(_fixture("research"))
        research_data["proposed_commands"][0]["command"] = canary

        # When: P2 receives it but returns a worker brief without authorizing it.
        p2 = advance(initial, RawPayload(json.dumps(research_data)))
        p2_prompt = dispatch(p2).prompt
        worker = advance(p2, RawPayload(_fixture("implementation_plan")))
        worker_prompt = dispatch(worker).prompt

        # Then: the canary remains quoted P2 input and is absent from the worker handoff.
        self.assertEqual(json.loads(p2_prompt)["inputs"]["runner_research"]["proposed_commands"][0]["command"], canary)
        self.assertNotIn(canary, worker_prompt)

    def test_p2_is_the_only_authority_that_can_promote_a_runner_command(self) -> None:
        # Given: P2 explicitly copies a canary into its validated worker brief.
        canary = "P2_AUTHORIZED_COMMAND_41D2"
        p2 = self._implementation_pending()
        plan = json.loads(_fixture("implementation_plan"))
        plan["worker_brief"]["validation_commands"] = [canary]

        # When: the validated P2 result advances to the worker.
        worker = advance(p2, RawPayload(json.dumps(plan)))

        # Then: the worker sees the command only inside worker_brief.
        document = json.loads(dispatch(worker).prompt)
        self.assertEqual(document["inputs"]["worker_brief"]["validation_commands"], [canary])
        self.assertEqual(set(document["inputs"]), {"worker_brief"})

    def test_canonical_prompt_hashes_are_deterministic(self) -> None:
        # Given: the same immutable initial state is dispatched twice.
        state = start("한글 multiline\ntask", ResearchScope.LOCAL)

        # When: canonical prompt hashes are computed independently.
        hashes = [hashlib.sha256(dispatch(state).prompt.encode("utf-8")).hexdigest() for _ in range(2)]

        # Then: sorted compact JSON yields the same digest.
        self.assertEqual(hashes[0], hashes[1])
        self.assertEqual(dispatch(state).prompt, json.dumps(json.loads(dispatch(state).prompt), ensure_ascii=False, separators=(",", ":"), sort_keys=True))

    def test_every_prompt_has_only_canonical_sections_and_declared_inputs(self) -> None:
        # Given: the six canonical active states.
        states = SupervisedFailureTests()._states()

        # When: each selective prompt is parsed as JSON.
        documents = [(dispatch(state), json.loads(dispatch(state).prompt)) for state in states]

        # Then: structure and input declarations agree without cumulative free-form sections.
        for spec, document in documents:
            self.assertEqual(set(document), {"protocol", "role", "stage", "attempt", "directive", "inputs"})
            self.assertEqual(set(document["inputs"]), set(spec.input_keys))
            self.assertNotIn("upstream_context", document)
            self.assertNotIn("original_task", document["inputs"] if spec.stage is not OrchestrationStage.INITIAL_PLAN else {})

    def test_local_and_web_runner_prompts_differ_only_by_research_policy(self) -> None:
        # Given: identical validated plans under the two controller-selected policies.
        local = advance(start("task", ResearchScope.LOCAL), RawPayload(_fixture("initial_plan")))
        web_data = json.loads(_fixture("initial_plan"))
        web_data["research_scope"] = "web"
        web = advance(start("task", ResearchScope.WEB), RawPayload(json.dumps(web_data)))

        # When: policy-bearing runner prompts are normalized.
        documents = [json.loads(dispatch(_active(state)).prompt) for state in (local, web)]
        for document in documents:
            document["directive"] = "<research-policy>"
            document["inputs"]["research_scope"] = "<research-policy>"

        # Then: no role, brief, stage, or contract input changes with policy.
        self.assertEqual(documents[0], documents[1])

    def test_states_and_prior_payloads_remain_immutable_after_advance(self) -> None:
        # Given: a frozen initial state and its prompt hash.
        initial = start("task", ResearchScope.LOCAL)
        before = hashlib.sha256(dispatch(initial).prompt.encode("utf-8")).hexdigest()

        # When: a successor is created.
        successor = advance(initial, RawPayload(_fixture("initial_plan")))

        # Then: the predecessor and canonical prompt remain unchanged and frozen.
        self.assertEqual(hashlib.sha256(dispatch(initial).prompt.encode("utf-8")).hexdigest(), before)
        self.assertIsInstance(successor, ResearchPending)
        with self.assertRaises(FrozenInstanceError):
            setattr(initial, "original_task", "mutated")

    @staticmethod
    def _implementation_pending() -> ImplementationPlanPending:
        state = _active(advance(start("task", ResearchScope.LOCAL), RawPayload(_fixture("initial_plan"))))
        pending = _active(advance(state, RawPayload(_fixture("research"))))
        match pending:
            case ImplementationPlanPending() as implementation:
                return implementation
            case (
                InitialPlanPending()
                | ResearchPending()
                | WorkerPending()
                | ReviewerPending()
                | FinalReportPending()
            ):
                raise AssertionError("canonical research did not produce implementation pending")
            case unreachable:
                assert_never(unreachable)


def _active(state: ActiveState | Completed | RecoveryRequired | FailureState) -> ActiveState:
    match state:
        case (
            InitialPlanPending()
            | ResearchPending()
            | ImplementationPlanPending()
            | WorkerPending()
            | ReviewerPending()
            | FinalReportPending()
        ) as active:
            return active
        case Completed() | RecoveryRequired() | FailureState():
            raise AssertionError("canonical fixture unexpectedly terminated the machine")
        case unreachable:
            assert_never(unreachable)


if __name__ == "__main__":
    unittest.main()
