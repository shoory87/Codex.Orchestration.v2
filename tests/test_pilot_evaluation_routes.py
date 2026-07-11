from __future__ import annotations

from pathlib import Path

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase


class PilotEvaluationRouteTests(PilotEvaluationTestCase):
    def assert_telemetry_failure(self, run_id: str, environment: dict[str, str]) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "3",
            "-RunId",
            run_id,
            environment=environment,
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows(run_id)[0]["telemetry_validation_ok"], "False")

    def test_independent_git_workspace_diff_does_not_dirty_source(self) -> None:
        source_before = self.git("status", "--short").stdout

        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "git-isolation",
            environment={"PILOT_STUB_TRACKED_CHANGE": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        workspace = Path(self.read_rows("git-isolation")[0]["workspace"])
        self.assertEqual(self.git("status", "--short", cwd=workspace).stdout, " M README.md\n")
        self.assertEqual(self.git("status", "--short").stdout, source_before)

    def test_rejects_reversed_route_order(self) -> None:
        self.assert_telemetry_failure("route-order", {"PILOT_STUB_REVERSE_ROLES": "1"})

    def test_rejects_wrong_model(self) -> None:
        self.assert_telemetry_failure("route-model", {"PILOT_STUB_MODEL_OVERRIDE": "wrong-model"})

    def test_rejects_wrong_reasoning_effort(self) -> None:
        self.assert_telemetry_failure("route-effort", {"PILOT_STUB_EFFORT_OVERRIDE": "wrong-effort"})

    def test_rejects_wrong_sandbox(self) -> None:
        self.assert_telemetry_failure("route-sandbox", {"PILOT_STUB_SANDBOX_OVERRIDE": "wrong-sandbox"})

    def test_derives_requested_role_from_cli_agent_path(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "1",
            "-RunId",
            "role-path",
            environment={"PILOT_STUB_ROLE_IN_PATH": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read_rows("role-path")[0]["telemetry_validation_ok"], "True")

    def test_empty_final_response_makes_runner_fail(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "missing-final",
            environment={"PILOT_STUB_OMIT_FINAL": "1"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("missing-final")[0]["final_validation_ok"], "False")
