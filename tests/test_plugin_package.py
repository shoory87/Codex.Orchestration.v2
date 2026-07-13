from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-orchestration"


class PluginPackageTests(unittest.TestCase):
    def test_plugin_bundles_skill_runtime_and_default_role_contracts(self) -> None:
        manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
        skill = PLUGIN / "skills" / "codex-orchestrator"

        self.assertEqual(manifest["name"], "codex-orchestration")
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(
            manifest["interface"]["defaultPrompt"],
            "Use $codex-orchestrator to implement and independently review this bounded change.",
        )
        self.assertTrue((skill / "SKILL.md").is_file())
        self.assertTrue((skill / "scripts" / "run_orchestration.py").is_file())
        self.assertTrue((skill / "references" / "default-roles.toml").is_file())
        self.assertTrue((skill / "references" / "reviewer-output.schema.json").is_file())

    def test_reviewer_contract_requests_schema_only_json(self) -> None:
        skill = PLUGIN / "skills" / "codex-orchestrator"
        with (skill / "references" / "default-roles.toml").open("rb") as file:
            roles = tomllib.load(file)["roles"]
        instructions = roles["reviewer"]["developer_instructions"]
        schema = json.loads((skill / "references" / "reviewer-output.schema.json").read_text(encoding="utf-8"))

        self.assertIn("Return only one JSON object", instructions)
        self.assertIn("controller-supplied output schema", instructions)
        self.assertNotIn("Return: status", instructions)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["required"], ["verdict", "summary", "findings"])
        self.assertEqual(schema["properties"]["verdict"]["enum"], ["approved", "changes_required"])

    def test_public_role_config_is_separate_from_pilot_performance_profiles(self) -> None:
        runtime = PLUGIN / "skills" / "codex-orchestrator" / "scripts" / "run_orchestration.py"
        pilot = ROOT / "scripts" / "Invoke-PilotEvaluation.ps1"
        pilot_guide = ROOT / "docs" / "pilot-evaluation.md"
        install_en = ROOT / "docs" / "INSTALL.en.md"
        install_ko = ROOT / "docs" / "INSTALL.ko.md"
        readme = ROOT / "README.md"

        self.assertIn('parser.add_argument("--role-config", type=Path)', runtime.read_text(encoding="utf-8"))
        self.assertNotIn("role-config", pilot.read_text(encoding="utf-8").lower())
        self.assertIn("pilot-only", pilot_guide.read_text(encoding="utf-8").lower())
        self.assertIn("does not change the public plugin defaults", pilot_guide.read_text(encoding="utf-8"))
        self.assertIn("not a release result", pilot_guide.read_text(encoding="utf-8").lower())
        self.assertIn("not an acceptance-evaluation profile", install_en.read_text(encoding="utf-8").lower())
        self.assertIn("파일럿 평가 프로필이 아닙니다", install_ko.read_text(encoding="utf-8"))
        self.assertIn("파일럿 평가 프로필과는 별개", readme.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
