from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import TypedDict

from tests.pilot_evaluation_test_support import AGENTS, DEVELOPER_INSTRUCTIONS
from tests.wrapper_test_support import WrapperTestCase


class RouteResult(TypedDict):
    success: bool
    actual_route: list[str]
    recovery_count: int
    events: str
    diagnostics: str
    failure: str
    dispatches: str


class WrapperRouteBoundaryTests(WrapperTestCase):
    def _route_result(self, process: subprocess.CompletedProcess[str]) -> RouteResult:
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def _read_jsonl(self, path: str) -> list[dict[str, str | int]]:
        return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]

    def test_snapshots_all_contracts_before_worker_can_mutate_toml(self) -> None:
        output = self.artifact_path("contract-snapshot")

        result = self._route_result(
            self.run_route(
                ("worker", "reviewer"),
                output_directory=output,
                environment={
                    "PILOT_STUB_MUTATE_ROLE_CONTRACTS": "1",
                    "PILOT_STUB_REVIEWER_VERDICTS": "changes_required,approved",
                },
            )
        )
        dispatches = self._read_jsonl(result["dispatches"])
        reviewer_prompt = output.joinpath("dispatch-02-reviewer", "captured-prompt.txt").read_text(
            encoding="utf-8"
        )
        recovery_prompt = output.joinpath("dispatch-03-worker", "captured-prompt.txt").read_text(
            encoding="utf-8"
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["actual_route"], ["worker", "reviewer", "worker", "reviewer"])
        self.assertEqual(
            [(item["model"], item["reasoning_effort"], item["sandbox"]) for item in dispatches],
            [AGENTS[role] for role in result["actual_route"]],
        )
        self.assertIn(DEVELOPER_INSTRUCTIONS["reviewer"], reviewer_prompt)
        self.assertIn(DEVELOPER_INSTRUCTIONS["worker"], recovery_prompt)
        self.assertNotIn("MUTATED INSTRUCTIONS", reviewer_prompt + recovery_prompt)

    def test_rejects_empty_route_components(self) -> None:
        for route in (("", "runner", ""), ("worker", "", "reviewer")):
            with self.subTest(route=route):
                process = self.run_route(route)

                self.assertNotEqual(process.returncode, 0)
                self.assertIn("route", process.stderr.lower())

    def test_rejects_case_variant_route_roles(self) -> None:
        for route in (("RUNNER",), ("Worker", "reviewer"), ("worker", "Reviewer")):
            with self.subTest(route=route):
                process = self.run_route(route)

                self.assertNotEqual(process.returncode, 0)
                self.assertIn("route", process.stderr.lower())

    def test_rejects_case_variant_reviewer_keys_and_values(self) -> None:
        raw_outputs = (
            '{"Verdict":"approved","summary":"ok","findings":[]}',
            '{"verdict":"Approved","summary":"ok","findings":[]}',
        )
        for raw_output in raw_outputs:
            with self.subTest(raw_output=raw_output):
                result = self._route_result(
                    self.run_route(
                        ("worker", "reviewer"),
                        environment={"PILOT_STUB_REVIEWER_RAW": raw_output},
                    )
                )

                self.assertFalse(result["success"])
                self.assertIn("reviewer", result["failure"].lower())

    def test_oversized_context_preserves_every_provenance_label(self) -> None:
        output = self.artifact_path("bounded-labels")

        result = self._route_result(
            self.run_route(
                ("deep-reasoner", "worker", "reviewer"),
                output_directory=output,
                environment={"PILOT_STUB_ROLE_RESPONSE_SIZE": "20000"},
            )
        )
        reviewer_prompt = output.joinpath("dispatch-03-reviewer", "captured-prompt.txt").read_text(
            encoding="utf-8"
        )
        upstream = reviewer_prompt.split("Upstream context:\n", maxsplit=1)[1]

        self.assertTrue(result["success"])
        self.assertIn("Completed deep-reasoner result:", upstream)
        self.assertIn("Completed worker result:", upstream)
        self.assertLessEqual(len(upstream), 12000)

    def test_invalid_role_stdout_never_enters_aggregate_events(self) -> None:
        result = self._route_result(
            self.run_route(("runner",), environment={"PILOT_STUB_INVALID_JSON": "1"})
        )
        event_lines = Path(result["events"]).read_text(encoding="utf-8").splitlines()

        self.assertFalse(result["success"])
        self.assertTrue(all(json.loads(line) for line in event_lines))
        self.assertNotIn("not-json", "\n".join(event_lines))
        self.assertIn("invalid json", Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower())
        self.assertIn("role session validation failed", result["failure"].lower())

    def test_rejects_missing_invalid_and_reversed_timestamps(self) -> None:
        for timestamp_mode in ("missing", "invalid", "backwards"):
            with self.subTest(timestamp_mode=timestamp_mode):
                result = self._route_result(
                    self.run_route(
                        ("runner",),
                        environment={"PILOT_STUB_TIMESTAMP_MODE": timestamp_mode},
                    )
                )

                self.assertFalse(result["success"])
                dispatches = self._read_jsonl(result["dispatches"])
                self.assertIn("timestamp", str(dispatches[0]["failure"]).lower())
                self.assertIn("timestamp", result["failure"].lower())

    def test_rejects_overlapping_dispatch_timestamps(self) -> None:
        result = self._route_result(
            self.run_route(
                ("worker", "reviewer"),
                environment={"PILOT_STUB_COMPLETION_DELAY_SECONDS": "60"},
            )
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["actual_route"], ["worker", "reviewer"])
        self.assertIn("sequential", result["failure"].lower())
