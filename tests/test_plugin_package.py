from __future__ import annotations

import json
import sys
import unittest
from dataclasses import FrozenInstanceError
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

    def test_packaged_defaults_and_schema_execute_through_runtime_apis(self) -> None:
        # Given: only public packaged runtime APIs on the import path.
        scripts = PLUGIN / "skills" / "codex-orchestrator" / "scripts"
        sys.path.insert(0, str(scripts))
        self.addCleanup(sys.path.remove, str(scripts))
        from orchestration_config import RoleName, load_role_catalog
        from orchestration_contract_models import Stage
        from orchestration_schema_validation import load_schema

        # When: defaults and one canonical schema are loaded by runtime code.
        catalog = load_role_catalog(ROOT)
        schema = load_schema(Stage.INITIAL_PLAN)

        # Then: instructions are immutable/nonblank and the schema has its semantic identity.
        self.assertTrue(all(catalog.get(role).developer_instructions.strip() for role in RoleName))
        with self.assertRaises(FrozenInstanceError):
            setattr(catalog.runner, "model", "mutated")
        self.assertEqual(schema["$id"], "urn:codex-orchestration:initial_plan:v1")


if __name__ == "__main__":
    unittest.main()
