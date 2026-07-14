from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-orchestration-v2"
MARKETPLACE = ROOT / ".agents" / "plugins" / "marketplace.json"


class PluginPackageTests(unittest.TestCase):
    def test_marketplace_uses_a_unique_v2_source_identity(self) -> None:
        # Given: the marketplace metadata shipped with the v2 plugin.
        marketplace = json.loads(MARKETPLACE.read_text(encoding="utf-8"))

        # When: its source identity is inspected.
        source_name = marketplace["name"]

        # Then: it cannot collide with the default personal v0.1 marketplace.
        self.assertEqual(source_name, "codex-orchestration-v2-marketplace")

    def test_plugin_bundles_skill_runtime_and_default_role_contracts(self) -> None:
        manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))

        self.assertEqual(manifest["name"], "codex-orchestration-v2")
        self.assertEqual(manifest["version"], "0.2.0")
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertTrue((PLUGIN / "skills" / "codex-orchestrator-v2" / "SKILL.md").is_file())
        self.assertTrue((PLUGIN / "skills" / "codex-orchestrator-v2" / "scripts" / "run_orchestration.py").is_file())
        self.assertTrue((PLUGIN / "skills" / "codex-orchestrator-v2" / "references" / "default-roles.toml").is_file())

    def test_packaged_defaults_and_schema_execute_through_runtime_apis(self) -> None:
        # Given: only public packaged runtime APIs on the import path.
        scripts = PLUGIN / "skills" / "codex-orchestrator-v2" / "scripts"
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

    def test_package_validator_rejects_stale_public_identity(self) -> None:
        from scripts.orchestration_package_validation import validate_package
        from tests.todo10_package_test_support import copy_validation_repository

        # Given: a complete, valid copy of the v2 package contract.
        with tempfile.TemporaryDirectory() as temporary:
            root = copy_validation_repository(Path(temporary))
            manifest_path = root / "plugins/codex-orchestration-v2/.codex-plugin/plugin.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

            # When: the public plugin identity is changed back to the stale value.
            manifest["name"] = "codex-orchestration"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            # Then: the validator reports the dedicated identity failure.
            self.assertTrue(
                any(error.startswith("manifest.identity") for error in validate_package(root))
            )

    def test_package_validator_rejects_stale_public_path(self) -> None:
        from scripts.orchestration_package_validation import validate_package
        from tests.todo10_package_test_support import copy_validation_repository

        # Given: a complete, valid copy of the v2 package contract.
        with tempfile.TemporaryDirectory() as temporary:
            root = copy_validation_repository(Path(temporary))
            plugin_path = root / "plugins/codex-orchestration-v2"
            stale_path = root / "plugins/codex-orchestration"

            # When: the package directory is restored to the stale public path.
            plugin_path.rename(stale_path)

            # Then: the v2 package loader rejects the missing required location.
            self.assertTrue(
                any(error.startswith("manifest.missing") for error in validate_package(root))
            )


if __name__ == "__main__":
    unittest.main()
