from __future__ import annotations

import json
from pathlib import Path

from tests.pilot_evaluation_test_support import BOUNDARIES, PilotEvaluationTestCase


class PilotEvaluationTests(PilotEvaluationTestCase):
    def test_accepts_comma_delimited_cases_on_windows_powershell(self) -> None:
        result = self.run_runner("-Mode", "all", "-Cases", "1,3", "-RunId", "binding")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.read_rows("binding")), 4)

    def test_rejects_case_outside_supported_range(self) -> None:
        result = self.run_runner("-Mode", "baseline", "-Cases", "9", "-RunId", "range")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("1 through 8", result.stderr)

    def test_sends_quoted_prompt_through_stdin(self) -> None:
        result = self.run_runner("-Mode", "baseline", "-Cases", "3", "-RunId", "quoted")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        captured = self.result_dir("quoted").glob("*/captured-prompt.txt")
        self.assertIn('"Hello, <name>!"', next(captured).read_text(encoding="utf-8"))

    def test_separates_stderr_from_json_events(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "diagnostic",
            environment={"PILOT_STUB_DIAGNOSTIC": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        row = self.read_rows("diagnostic")[0]
        event_lines = Path(row["events"]).read_text(encoding="utf-8-sig").splitlines()
        self.assertTrue(all(json.loads(line) for line in event_lines if line.strip()))
        self.assertIn("stub diagnostic", Path(row["diagnostics"]).read_text(encoding="utf-8-sig"))

    def test_invalid_json_event_makes_runner_fail(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "invalid-json",
            environment={"PILOT_STUB_INVALID_JSON": "1"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("invalid-json")[0]["event_validation_ok"], "False")

    def test_child_exit_failure_propagates_after_summary(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "child-failure",
            environment={"PILOT_STUB_EXIT_CODE": "2"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("child-failure")[0]["exit_code"], "2")

    def test_removes_stale_run_artifacts(self) -> None:
        stale = self.result_dir("stale") / "old"
        stale.mkdir(parents=True)
        stale.joinpath("marker.txt").write_text("stale", encoding="utf-8")

        result = self.run_runner("-Mode", "baseline", "-Cases", "1", "-RunId", "stale")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(stale.exists())

    def test_each_mode_receives_a_pristine_isolated_workspace(self) -> None:
        result = self.run_runner("-Mode", "all", "-Cases", "3", "-RunId", "isolation")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.read_rows("isolation")
        workspaces = [Path(row["workspace"]) for row in rows]
        self.assertEqual(len(set(workspaces)), 2)
        self.assertEqual(
            {path.joinpath("work", "case-03", "mode.txt").read_text(encoding="utf-8") for path in workspaces},
            {"baseline", "orchestrated"},
        )

    def test_records_complete_child_dispatch_telemetry(self) -> None:
        result = self.run_runner("-Mode", "orchestrated", "-Cases", "3", "-RunId", "telemetry")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        row = self.read_rows("telemetry")[0]
        dispatches = [
            json.loads(line)
            for line in Path(row["telemetry"]).read_text(encoding="utf-8-sig").splitlines()
            if line.strip()
        ]
        self.assertEqual([entry["requested_role"] for entry in dispatches], ["worker", "reviewer"])

    def test_missing_child_telemetry_makes_orchestrated_run_fail(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "1",
            "-RunId",
            "missing-telemetry",
            environment={"PILOT_STUB_OMIT_TELEMETRY": "1"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("missing-telemetry")[0]["telemetry_validation_ok"], "False")

    def test_utf8_boundary_preflight_rejects_inexact_readme(self) -> None:
        self.write_readme(BOUNDARIES[:-1])

        result = self.run_runner("-Mode", "baseline", "-Cases", "1", "-RunId", "utf8")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("boundary", result.stderr.lower())
