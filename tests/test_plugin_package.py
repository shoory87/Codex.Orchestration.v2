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


if __name__ == "__main__":
    unittest.main()
