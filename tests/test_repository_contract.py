from __future__ import annotations

import unittest
from pathlib import Path

from scripts.validate_orchestration import validate_agents, validate_skill


ROOT = Path(__file__).resolve().parents[1]


class RepositoryContractTests(unittest.TestCase):
    def test_agent_contract(self) -> None:
        self.assertEqual(validate_agents(ROOT), [])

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


if __name__ == "__main__":
    unittest.main()
