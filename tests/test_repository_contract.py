from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

from scripts.validate_orchestration import validate_agents, validate_skill


ROOT = Path(__file__).resolve().parents[1]


class RepositoryContractTests(unittest.TestCase):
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
        skill = ROOT.joinpath(".agents", "skills", "codex-orchestrator", "SKILL.md").read_text(encoding="utf-8")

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
        skill = ROOT.joinpath(".agents", "skills", "codex-orchestrator", "SKILL.md").read_text(encoding="utf-8")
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
        test_names = {
            3: "test_greeting.py",
            4: "test_calculator.py",
            5: "test_inventory.py",
            6: "test_orders.py",
            7: "test_cache.py",
            8: "test_transfer.py",
        }
        prompt_root = ROOT / "tests" / "pilot-prompts"
        for case, test_name in test_names.items():
            prompt = next(prompt_root.glob(f"{case:02d}-*.txt")).read_text(encoding="utf-8")
            command = f"python -m unittest -v work/case-{case:02d}/{test_name}"
            with self.subTest(case=case):
                self.assertIn(command, prompt)
                self.assertIn("repository root", prompt.lower())
                self.assertIn("no command chaining", prompt.lower())
                if case in (4, 6, 7):
                    self.assertIn("same exact command", prompt.lower())


if __name__ == "__main__":
    unittest.main()
