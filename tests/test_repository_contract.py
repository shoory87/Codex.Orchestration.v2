from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path

from scripts.validate_orchestration import validate_agents, validate_skill
from tests.fixtures.pilot_cache_diagnosis_fixture import CACHE_DIAGNOSIS_COMMAND


ROOT = Path(__file__).resolve().parents[1]


class RepositoryContractTests(unittest.TestCase):
    def test_ci_workflow_has_portable_windows_and_opt_in_live_boundaries(self) -> None:
        # Given: a workflow encoded as JSON-compatible YAML for stdlib parsing.
        try:
            workflow = json.loads(
                ROOT.joinpath(".github", "workflows", "test.yml").read_text(encoding="utf-8")
            )
        except json.JSONDecodeError as exc:
            self.fail(f"workflow must be JSON-compatible YAML: {exc}")

        # When: job contracts are inspected as structured data.
        jobs = workflow["jobs"]
        portable = jobs["portable"]
        windows = jobs["windows-repository"]
        live = jobs["live-codex"]

        # Then: portable coverage is a three-OS exact module command, while platform/live work is isolated.
        self.assertEqual(
            portable["strategy"]["matrix"]["os"],
            ["windows-latest", "macos-latest", "ubuntu-latest"],
        )
        portable_command = portable["steps"][-1]["run"]
        for module in (
            "tests.test_plugin_package",
            "tests.test_plugin_role_config",
            "tests.test_orchestrated_contracts",
            "tests.test_orchestrated_state_machine",
            "tests.test_plugin_role_session",
            "tests.test_plugin_runtime_cli",
        ):
            self.assertIn(module, portable_command)
        windows_commands = "\n".join(step.get("run", "") for step in windows["steps"])
        self.assertIn("unittest discover", windows_commands)
        self.assertIn("validate_orchestration.py --scope all", windows_commands)
        self.assertIn("workflow_dispatch", live["if"])
        self.assertIn("run_live_codex", live["if"])
        self.assertNotIn("pull_request", live["if"])
        self.assertEqual(live["env"]["CODEX_LIVE_ACCEPTANCE"], "true")

    def test_live_codex_secret_is_scoped_only_to_the_live_smoke_step(self) -> None:
        # Given: the JSON-compatible YAML workflow contract.
        workflow = json.loads(
            ROOT.joinpath(".github", "workflows", "test.yml").read_text(encoding="utf-8")
        )

        # When: the opt-in live Codex job's environment boundaries are inspected.
        live = workflow["jobs"]["live-codex"]
        steps_by_name = {step.get("name"): step for step in live["steps"]}
        install = steps_by_name["Install Codex"]
        smoke = steps_by_name["Read-only live smoke"]
        steps_receiving_key = [
            step["name"]
            for step in live["steps"]
            if "OPENAI_API_KEY" in step.get("env", {})
        ]

        # Then: package installation cannot inherit the key, while the smoke safely skips if absent.
        self.assertNotIn("OPENAI_API_KEY", live["env"])
        for job in workflow["jobs"].values():
            self.assertNotIn("secrets.", job.get("if", ""))
            for step in job["steps"]:
                self.assertNotIn("secrets.", step.get("if", ""))
        self.assertNotIn("OPENAI_API_KEY", install.get("env", {}))
        self.assertEqual(steps_receiving_key, ["Read-only live smoke"])
        self.assertEqual(
            smoke["env"]["OPENAI_API_KEY"], "${{ secrets.OPENAI_API_KEY }}"
        )
        self.assertEqual(smoke["shell"], "pwsh")
        self.assertIn("if (-not $env:OPENAI_API_KEY)", smoke["run"])
        self.assertIn("Live Codex smoke skipped: credentials unavailable.", smoke["run"])
        self.assertIn("exit 0", smoke["run"])
        self.assertLess(
            smoke["run"].index("if (-not $env:OPENAI_API_KEY)"),
            smoke["run"].index("run_orchestration.py"),
        )

    def test_agent_contract(self) -> None:
        self.assertEqual(validate_agents(ROOT), [])

    def test_runner_honors_explicit_response_format_before_fallback_envelope(self) -> None:
        runner = tomllib.loads(ROOT.joinpath(".codex", "agents", "runner.toml").read_text(encoding="utf-8"))
        instructions = runner["developer_instructions"]

        explicit_format_rule = (
            "When the original task explicitly requires a response shape or exact format, "
            "return only that requested format."
        )
        fallback_rule = (
            "Otherwise, return: status, files or commands inspected, concise findings, "
            "uncertainty, and next action."
        )
        self.assertIn(explicit_format_rule, instructions)
        self.assertIn(fallback_rule, instructions)
        self.assertLess(instructions.index(explicit_format_rule), instructions.index(fallback_rule))
        self.assertNotIn("\nReturn:", instructions)

    def test_orchestrator_and_runner_share_explicit_response_format_precedence(self) -> None:
        runner = tomllib.loads(ROOT.joinpath(".codex", "agents", "runner.toml").read_text(encoding="utf-8"))
        runner_instructions = runner["developer_instructions"]
        skill = ROOT.joinpath(".agents", "skills", "codex-orchestrator-v2", "SKILL.md").read_text(encoding="utf-8")

        explicit_format_rule = (
            "When the original task explicitly requires a response shape or exact format, "
            "return only that requested format."
        )
        skill_fallback_rule = (
            "When no response format is prescribed, return status, files, validation, risks, and next action."
        )
        self.assertIn(explicit_format_rule, runner_instructions)
        self.assertEqual(skill.count(explicit_format_rule), 2)
        self.assertEqual(skill.count(skill_fallback_rule), 2)
        self.assertNotIn("Return status, files, validation, risks, and next action.", skill)
        self.assertNotIn("Every agent response must return:", skill)

    def test_skill_contract(self) -> None:
        self.assertEqual(validate_skill(ROOT), [])
        skill = ROOT.joinpath(".agents", "skills", "codex-orchestrator-v2", "SKILL.md").read_text(encoding="utf-8")
        for marker in (
            "hosted v2 schema",
            "Invoke-CodexOrchestration.ps1",
            "read-only policy",
            "does not modify global config",
            "CODEX_HOME/sessions",
        ):
            self.assertIn(marker, skill)
        self.assertNotIn("any file under the user's `~/.codex`", skill)

    def test_evaluator_uses_wrapper_without_native_telemetry_module(self) -> None:
        evaluator = ROOT.joinpath("scripts", "Invoke-PilotEvaluation.ps1").read_text(encoding="utf-8")

        self.assertIn("Invoke-CodexOrchestration.ps1", evaluator)
        self.assertNotIn("PilotEvaluation.Telemetry.ps1", evaluator)
        self.assertFalse(ROOT.joinpath("scripts", "PilotEvaluation.Telemetry.ps1").exists())

    def test_evaluator_never_executes_generated_python(self) -> None:
        cases = ROOT.joinpath("scripts", "PilotEvaluation.Cases.ps1").read_text(encoding="utf-8")
        validator = ROOT.joinpath("scripts", "pilot_static_validation.py").read_text(encoding="utf-8")

        self.assertNotIn("Invoke-PilotUnittest", cases)
        self.assertNotIn("Invoke-PilotPythonCheck", cases)
        self.assertNotIn("python -m unittest", cases)
        self.assertNotIn("python -c", cases)
        self.assertFalse(ROOT.joinpath("scripts", "PilotEvaluation.Behavior.ps1").exists())
        self.assertIn("ast.parse", validator)
        self.assertNotIn("importlib", validator)

    def test_rollout_reader_is_bounded_and_locking(self) -> None:
        safe_io_path = ROOT.joinpath("scripts", "PilotEvaluation.SafeIO.ps1")

        self.assertTrue(safe_io_path.is_file())
        safe_io = safe_io_path.read_text(encoding="utf-8")
        self.assertIn("[System.IO.FileShare]::None", safe_io)
        self.assertIn("PilotMaxRolloutBytes", safe_io)
        self.assertIn("PilotMaxLineBytes", safe_io)
        self.assertIn("PilotMaxLineChars", safe_io)
        self.assertIn("PilotMaxRecords", safe_io)
        self.assertIn("ReparsePoint", safe_io)

    def test_implementation_prompts_prescribe_exact_root_unittest_commands(self) -> None:
        prompt_root = ROOT / "tests" / "pilot-prompts"
        for case in range(3, 9):
            prompt = next(prompt_root.glob(f"{case:02d}-*.txt")).read_text(encoding="utf-8")
            command = f"python -m unittest discover -s work/case-{case:02d} -v"
            with self.subTest(case=case):
                self.assertIn(command, prompt)
                self.assertIn("repository root", prompt.lower())
                self.assertIn("no command chaining", prompt.lower())
                if case in (4, 6, 7):
                    self.assertIn("same exact command", prompt.lower())

    def test_case_seven_prompt_orders_exact_diagnosis_before_edit(self) -> None:
        prompt = ROOT.joinpath("tests", "pilot-prompts", "07-root-cause.txt").read_text(
            encoding="utf-8"
        )
        red_command = "python -m unittest discover -s work/case-07 -v"

        self.assertIn(CACHE_DIAGNOSIS_COMMAND, prompt)
        self.assertLess(prompt.index(red_command), prompt.index(CACHE_DIAGNOSIS_COMMAND))
        self.assertLess(prompt.index(CACHE_DIAGNOSIS_COMMAND), prompt.index("apply the minimal fix"))


if __name__ == "__main__":
    unittest.main()
