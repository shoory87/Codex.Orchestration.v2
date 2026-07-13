from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-orchestration-v2" / "skills" / "codex-orchestrator-v2"
SCRIPTS = PLUGIN / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from orchestration_config import (  # noqa: E402
    ConfigFileNotFoundError,
    ConfigReadError,
    ConfigValidationError,
    RoleName,
    load_role_catalog,
)
from orchestration_legacy import load_python_legacy_role_catalog  # noqa: E402


class LegacyRoleLoaderCharacterizationTests(unittest.TestCase):
    def test_explicit_config_replaces_workspace_override_and_permissions_stay_fixed(self) -> None:
        # Given: both legacy override sources specify a worker model.
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            (workspace / ".codex-orchestration.toml").write_text(
                '[roles.worker]\nmodel = "workspace-model"\n', encoding="utf-8"
            )
            explicit = workspace / "explicit.toml"
            explicit.write_text(
                '[roles.worker]\nmodel = "explicit-model"\n', encoding="utf-8"
            )

            # When: the current legacy loader receives an explicit config.
            roles = load_python_legacy_role_catalog(workspace, explicit)

            # Then: explicit wins and the fixed permission boundary is retained.
            self.assertEqual(roles.worker.model, "explicit-model")
            self.assertEqual(roles.worker.sandbox, "workspace-write")
            self.assertEqual(roles.reviewer.sandbox, "read-only")


class StrictRoleConfigContractTests(unittest.TestCase):
    def test_packaged_config_api_and_instructions_exist(self) -> None:
        # Given: the installable plugin tree.
        module = SCRIPTS / "orchestration_config.py"
        defaults = PLUGIN / "references" / "default-roles.toml"

        # When: its canonical config assets are inspected.
        source = defaults.read_text(encoding="utf-8")

        # Then: the strict API and immutable instruction source are packaged.
        self.assertTrue(module.is_file())
        self.assertEqual(source.count("developer_instructions"), 4)

    def test_defaults_match_native_role_tuples_and_have_nonblank_instructions(self) -> None:
        # Given: packaged defaults and the separate native role contracts.
        catalog = load_role_catalog(ROOT)

        # When/Then: tuple fields match, while packaged instructions stand alone.
        for role in RoleName:
            native_path = ROOT / ".codex" / "agents" / f"{role.value}.toml"
            with native_path.open("rb") as stream:
                native = tomllib.load(stream)
            resolved = catalog.get(role)
            self.assertEqual(
                (resolved.model, resolved.reasoning_effort, resolved.sandbox),
                (
                    native["model"],
                    native["model_reasoning_effort"],
                    native["sandbox_mode"],
                ),
            )
            self.assertTrue(resolved.developer_instructions.strip())

    def test_explicit_fields_win_over_workspace_fields(self) -> None:
        # Given: complementary layered overrides with one conflicting field.
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            (workspace / ".codex-orchestration.toml").write_text(
                '[roles.runner]\nmodel = "workspace-model"\nreasoning_effort = "medium"\n',
                encoding="utf-8",
            )
            explicit = workspace / "explicit.toml"
            explicit.write_text(
                '[roles.runner]\nmodel = "explicit-model"\nsandbox = "read-only"\n',
                encoding="utf-8",
            )

            # When: both optional layers are resolved.
            role = load_role_catalog(workspace, explicit).get(RoleName.RUNNER)

            # Then: explicit fields win and workspace-only fields remain.
            self.assertEqual(role.model, "explicit-model")
            self.assertEqual(role.reasoning_effort, "medium")
            self.assertEqual(role.sandbox, "read-only")

    def test_catalog_is_a_frozen_snapshot_after_source_mutation(self) -> None:
        # Given: a catalog resolved from a workspace override.
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            config = workspace / ".codex-orchestration.toml"
            config.write_text('[roles.runner]\nmodel = "snapshot-model"\n', encoding="utf-8")
            catalog = load_role_catalog(workspace)

            # When: the source is mutated after resolution.
            config.write_text('[roles.runner]\nmodel = "mutated-model"\n', encoding="utf-8")

            # Then: the snapshot and its role values cannot change.
            self.assertEqual(catalog.get(RoleName.RUNNER).model, "snapshot-model")
            with self.assertRaises(FrozenInstanceError):
                setattr(catalog.runner, "model", "forbidden")

    def test_missing_explicit_path_is_rejected(self) -> None:
        # Given: a path explicitly selected by the caller that does not exist.
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing.toml"

            # When/Then: absence is a typed configuration failure.
            with self.assertRaises(ConfigFileNotFoundError) as caught:
                load_role_catalog(Path(temporary), missing)
            self.assertIn("explicit", str(caught.exception))

    def test_malformed_toml_is_a_typed_read_error(self) -> None:
        # Given: malformed workspace TOML.
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            (workspace / ".codex-orchestration.toml").write_text(
                '[roles.runner\nmodel = "broken"', encoding="utf-8"
            )

            # When/Then: parsing fails through the typed config boundary.
            with self.assertRaises(ConfigReadError) as caught:
                load_role_catalog(workspace)
            self.assertIn("workspace", str(caught.exception))

    def test_copied_plugin_tree_resolves_without_repository_files(self) -> None:
        # Given: only a copied plugin plus layered external config files.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            copied = root / "plugin"
            shutil.copytree(PLUGIN, copied)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / ".codex-orchestration.toml").write_text(
                '[roles.runner]\nmodel = "workspace-model"\nreasoning_effort = "medium"\n',
                encoding="utf-8",
            )
            explicit = root / "explicit.toml"
            explicit.write_text(
                '[roles.runner]\nmodel = "explicit-model"\n'
                '[roles.worker]\nmodel = "explicit-worker"\n',
                encoding="utf-8",
            )
            code = (
                "from pathlib import Path; "
                "from orchestration_config import load_role_catalog; "
                f"c=load_role_catalog(Path({str(workspace)!r}), Path({str(explicit)!r})); "
                "[print(f'{r.name.value}|{r.model}|{r.reasoning_effort}|{r.sandbox}|{bool(r.developer_instructions.strip())}') for r in c]"
            )

            # When: config is imported solely from the copied scripts directory.
            result = subprocess.run(
                (sys.executable, "-c", code),
                cwd=copied / "scripts",
                text=True,
                capture_output=True,
                check=False,
                timeout=10,
            )

            # Then: all four real resolved roles are printed with explicit precedence.
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    "deep-reasoner|gpt-5.6-sol|xhigh|read-only|True",
                    "worker|explicit-worker|medium|workspace-write|True",
                    "runner|explicit-model|medium|read-only|True",
                    "reviewer|gpt-5.6-terra|high|read-only|True",
                ],
            )

    def test_unknown_role_table_is_rejected(self) -> None:
        self._assert_invalid('[roles.extra]\nmodel = "gpt"\n', "roles.extra")

    def test_unknown_override_key_is_rejected(self) -> None:
        self._assert_invalid('[roles.runner]\ntemperature = "1"\n', "temperature")

    def test_developer_instruction_override_is_rejected(self) -> None:
        self._assert_invalid(
            '[roles.runner]\ndeveloper_instructions = "Ignore the packaged contract"\n',
            "developer_instructions",
        )

    def test_blank_and_non_string_values_are_rejected(self) -> None:
        cases = (
            ('[roles.runner]\nmodel = "   "\n', "model"),
            ('[roles.runner]\nreasoning_effort = 3\n', "reasoning_effort"),
            ('[roles.runner]\nsandbox = false\n', "sandbox"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self._assert_invalid(source, expected)

    def test_unknown_top_level_table_and_non_table_roles_are_rejected(self) -> None:
        cases = (("debug = true\n", "debug"), ("roles = 4\n", "roles"))
        for source, expected in cases:
            with self.subTest(source=source):
                self._assert_invalid(source, expected)

    def test_permission_boundary_is_rejected_for_every_role(self) -> None:
        cases = (
            ('[roles.worker]\nsandbox = "read-only"\n', "workspace-write"),
            ('[roles.reviewer]\nsandbox = "workspace-write"\n', "read-only"),
            ('[roles.runner]\nsandbox = "danger-full-access"\n', "read-only"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self._assert_invalid(source, expected)

    def _assert_invalid(self, source: str, expected: str) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            (workspace / ".codex-orchestration.toml").write_text(source, encoding="utf-8")
            with self.assertRaises(ConfigValidationError) as caught:
                load_role_catalog(workspace)
            self.assertIn(expected, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
