from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-orchestration"


class PluginPackageTests(unittest.TestCase):
    def test_plugin_bundles_skill_runtime_and_default_role_contracts(self) -> None:
        manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))

        self.assertEqual(manifest["name"], "codex-orchestration")
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertTrue((PLUGIN / "skills" / "codex-orchestrator" / "SKILL.md").is_file())
        self.assertTrue((PLUGIN / "skills" / "codex-orchestrator" / "scripts" / "run_orchestration.py").is_file())
        self.assertTrue((PLUGIN / "skills" / "codex-orchestrator" / "references" / "default-roles.toml").is_file())


if __name__ == "__main__":
    unittest.main()
