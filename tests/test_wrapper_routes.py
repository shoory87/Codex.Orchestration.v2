from __future__ import annotations

import codecs
import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from tests.wrapper_test_support import WrapperTestCase


VALID_ROUTES = (
    ("runner",),
    ("worker", "reviewer"),
    ("deep-reasoner", "worker", "reviewer"),
)


class RouteResult(TypedDict):
    success: bool
    base_route: list[str]
    actual_route: list[str]
    recovery_count: int
    failure: str
    workspace: str
    output_directory: str
    events: str
    diagnostics: str
    final: str
    dispatches: str
    route_summary: str


class WrapperRouteTests(WrapperTestCase):
    def _route_result(self, process: subprocess.CompletedProcess[str]) -> RouteResult:
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def _read_jsonl(self, path: str) -> list[dict[str, str | int]]:
        return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]

    def test_accepts_only_exact_base_routes_in_sequential_order(self) -> None:
        for route in VALID_ROUTES:
            with self.subTest(route=route):
                output = self.artifact_path("-".join(route))

                result = self._route_result(self.run_route(route, output_directory=output))
                dispatches = self._read_jsonl(result["dispatches"])

                self.assertTrue(result["success"])
                self.assertEqual(result["base_route"], list(route))
                self.assertEqual(result["actual_route"], list(route))
                self.assertEqual([item["requested_role"] for item in dispatches], list(route))
                for current, following in zip(dispatches, dispatches[1:]):
                    completed = datetime.fromisoformat(str(current["completed_at"]).replace("Z", "+00:00"))
                    started = datetime.fromisoformat(str(following["started_at"]).replace("Z", "+00:00"))
                    self.assertLessEqual(completed, started)

    def test_rejects_missing_duplicate_reordered_and_unsupported_roles(self) -> None:
        invalid_routes = (
            (),
            ("worker",),
            ("reviewer",),
            ("reviewer", "worker"),
            ("worker", "worker", "reviewer"),
            ("runner", "reviewer"),
            ("unsupported",),
        )
        for route in invalid_routes:
            with self.subTest(route=route):
                process = self.run_route(route)

                self.assertNotEqual(process.returncode, 0)
                self.assertIn("route", process.stderr.lower())

    def test_hands_completed_results_forward_with_role_labels(self) -> None:
        output = self.artifact_path("context")

        result = self._route_result(
            self.run_route(("deep-reasoner", "worker", "reviewer"), output_directory=output)
        )

        worker_prompt = output.joinpath("dispatch-02-worker", "captured-prompt.txt").read_text(
            encoding="utf-8"
        )
        reviewer_prompt = output.joinpath("dispatch-03-reviewer", "captured-prompt.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("Completed deep-reasoner result:\nDEEP-REASONER_STUB_OK_1", worker_prompt)
        self.assertIn("Completed deep-reasoner result:\nDEEP-REASONER_STUB_OK_1", reviewer_prompt)
        self.assertIn("Completed worker result:\nWORKER_STUB_OK_1", reviewer_prompt)
        self.assertTrue(result["success"])

    def test_approval_uses_last_worker_result_and_aggregates_evidence(self) -> None:
        output = self.artifact_path("approved")

        result = self._route_result(
            self.run_route(
                ("worker", "reviewer"),
                output_directory=output,
                environment={"PILOT_STUB_DIAGNOSTIC": "1"},
            )
        )
        dispatches = self._read_jsonl(result["dispatches"])
        events = Path(result["events"]).read_bytes()

        self.assertEqual(Path(result["final"]).read_text(encoding="utf-8").strip(), "WORKER_STUB_OK_1")
        self.assertEqual([item["agent_id"] for item in dispatches], ["worker-01", "reviewer-01"])
        self.assertEqual(
            set(dispatches[0]),
            {
                "requested_role",
                "agent_id",
                "thread_id",
                "model",
                "reasoning_effort",
                "sandbox",
                "started_at",
                "completed_at",
                "completion",
                "exit_code",
                "failure",
                "source_rollout",
            },
        )
        self.assertEqual(dispatches[0]["failure"], "")
        self.assertFalse(events.startswith(codecs.BOM_UTF8))
        self.assertTrue(all(json.loads(line) for line in events.decode("utf-8").splitlines()))
        self.assertNotIn("stub diagnostic", events.decode("utf-8"))
        self.assertIn("stub diagnostic", Path(result["diagnostics"]).read_text(encoding="utf-8-sig"))
        reviewer_capture = self.read_role_capture(output / "dispatch-02-reviewer")
        self.assertEqual(
            Path(reviewer_capture["output_schema"]).resolve(),
            (self.root / "schemas" / "reviewer-output.schema.json").resolve(),
        )

    def test_performs_exactly_one_successful_recovery_cycle(self) -> None:
        output = self.artifact_path("recovery")
        task = "Repair the greeting behavior."

        result = self._route_result(
            self.run_route(
                ("worker", "reviewer"),
                task_prompt=task,
                output_directory=output,
                environment={"PILOT_STUB_REVIEWER_VERDICTS": "changes_required,approved"},
            )
        )
        correction_prompt = output.joinpath("dispatch-03-worker", "captured-prompt.txt").read_text(
            encoding="utf-8"
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["recovery_count"], 1)
        self.assertEqual(
            result["actual_route"],
            ["worker", "reviewer", "worker", "reviewer"],
        )
        self.assertIn(task, correction_prompt)
        self.assertIn("Stub reviewer verdict: changes_required.", correction_prompt)
        self.assertIn("Apply the requested correction.", correction_prompt)
        self.assertEqual(Path(result["final"]).read_text(encoding="utf-8").strip(), "WORKER_STUB_OK_2")

    def test_second_rejection_fails_after_four_dispatches(self) -> None:
        output = self.artifact_path("rejected")

        result = self._route_result(
            self.run_route(
                ("worker", "reviewer"),
                output_directory=output,
                environment={"PILOT_STUB_REVIEWER_VERDICTS": "changes_required,changes_required"},
            )
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["recovery_count"], 1)
        self.assertEqual(len(self._read_jsonl(result["dispatches"])), 4)
        self.assertEqual(Path(result["final"]).read_text(encoding="utf-8"), "")

    def test_invalid_reviewer_json_fails_closed_without_recovery(self) -> None:
        result = self._route_result(
            self.run_route(
                ("worker", "reviewer"),
                environment={"PILOT_STUB_INVALID_REVIEWER_JSON": "1"},
            )
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["recovery_count"], 0)
        self.assertEqual(result["actual_route"], ["worker", "reviewer"])
        self.assertIn("reviewer", Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower())

    def test_route_artifacts_are_confined_to_owned_output(self) -> None:
        output = self.artifact_path("owned-route")

        result = self._route_result(self.run_route(("runner",), output_directory=output))

        owned = output.resolve()
        for field in ("events", "diagnostics", "final", "dispatches", "route_summary"):
            self.assertTrue(Path(result[field]).resolve().is_relative_to(owned), field)
        summary = json.loads(Path(result["route_summary"]).read_text(encoding="utf-8"))
        self.assertEqual(summary, result)

    def test_rejects_existing_and_workspace_contained_output_before_dispatch(self) -> None:
        existing = self.artifact_path("existing-route-output")
        existing.mkdir()
        workspace_contained = self.root / "work" / "controller-route-output"

        for output in (existing, workspace_contained):
            with self.subTest(output=output):
                result = self.run_route(("runner",), output_directory=output)

                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(output.joinpath("dispatch-01-runner", "captured-invocation.json").exists())
