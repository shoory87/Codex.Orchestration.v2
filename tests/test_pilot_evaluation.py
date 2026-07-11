from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "Invoke-PilotEvaluation.ps1"
RUNNER_HELPER = ROOT / "scripts" / "PilotEvaluation.Common.ps1"
STUB = ROOT / "tests" / "fixtures" / "codex_stub.py"
BOUNDARIES = (
    "저장소 범위 설정만 사용합니다.",
    "사용자 전역 ~/.codex를 변경하지 않습니다.",
    "$codex-orchestrator를 명시적으로 호출할 때만 활성화됩니다.",
    "메인은 읽기 전용이며 worker만 소스 파일을 수정합니다.",
    "1차 파일럿은 hooks와 AGENTS.md를 사용하지 않습니다.",
)


class PilotEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "scripts").mkdir()
        (self.root / "tests" / "pilot-prompts").mkdir(parents=True)
        (self.root / "tests" / "pilot-fixtures").mkdir(parents=True)
        (self.root / ".codex" / "agents").mkdir(parents=True)
        (self.root / ".agents" / "skills" / "codex-orchestrator").mkdir(parents=True)
        shutil.copy2(RUNNER, self.root / "scripts" / RUNNER.name)
        shutil.copy2(RUNNER_HELPER, self.root / "scripts" / RUNNER_HELPER.name)
        (self.root / "scripts" / "validate_orchestration.py").write_text(
            "raise SystemExit(0)\n",
            encoding="utf-8",
        )
        (self.root / "tests" / "pilot-prompts" / "01-query.txt").write_text(
            "Inspect README.md as UTF-8 and return the exact five boundaries as JSON.\n",
            encoding="utf-8",
        )
        (self.root / "tests" / "pilot-prompts" / "03-small-implementation.txt").write_text(
            'Create work/case-03/greeting.py returning "Hello, <name>!".\n',
            encoding="utf-8",
        )
        fixture = self.root / "tests" / "pilot-fixtures" / "01-boundaries.json"
        fixture.write_text(json.dumps(BOUNDARIES, ensure_ascii=False), encoding="utf-8")
        self.write_readme(BOUNDARIES)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        wrapper = self.bin_dir / "codex.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{STUB}" %*\n', encoding="utf-8")
        self.codex_home = self.root / "codex-home"
        self.codex_home.mkdir()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_readme(self, boundaries: tuple[str, ...]) -> None:
        self.root.joinpath("README.md").write_text(
            "# Pilot\n\n## Pilot boundaries\n\n"
            + "".join(f"- {boundary}\n" for boundary in boundaries),
            encoding="utf-8",
        )

    def run_runner(
        self,
        *arguments: str,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        command = (
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.root / "scripts" / RUNNER.name),
            *arguments,
        )
        process_environment = os.environ.copy()
        process_environment["PATH"] = str(self.bin_dir) + os.pathsep + process_environment["PATH"]
        process_environment["CODEX_HOME"] = str(self.codex_home)
        if environment is not None:
            process_environment.update(environment)
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=process_environment,
        )

    def result_dir(self, run_id: str) -> Path:
        return self.root / "work" / "pilot-results" / run_id

    def read_rows(self, run_id: str) -> list[dict[str, str]]:
        with self.result_dir(run_id).joinpath("summary.csv").open(
            encoding="utf-8-sig",
            newline="",
        ) as handle:
            return list(csv.DictReader(handle))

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
        self.assertEqual({entry["requested_role"] for entry in dispatches}, {"worker", "reviewer"})
        required = {
            "requested_role",
            "agent_id",
            "thread_id",
            "model",
            "reasoning_effort",
            "sandbox",
            "started_at",
            "completed_at",
            "completion",
        }
        self.assertTrue(all(required <= entry.keys() for entry in dispatches))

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


if __name__ == "__main__":
    unittest.main()
