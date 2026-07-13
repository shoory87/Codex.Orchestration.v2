from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from tests.wrapper_test_support import ROOT, WrapperTestCase


RUNTIME_STUB = ROOT / "tests" / "fixtures" / "runtime_cli_stub.py"
CANONICAL = ROOT / "tests" / "fixtures" / "orchestrated" / "canonical"


class WrapperPythonAdapterTests(WrapperTestCase):
    def test_wrapper_is_a_thin_safe_python_task_file_adapter(self) -> None:
        source = (ROOT / "scripts" / "Invoke-CodexOrchestration.ps1").read_text(
            encoding="utf-8"
        )

        self.assertIn("--task-file", source)
        self.assertIn("powershell-legacy", source)
        self.assertIn("[ValidateSet('local', 'web')]", source)
        self.assertNotIn("Invoke-Expression", source)
        self.assertNotIn("CodexOrchestration.Session.ps1", source)
        self.assertNotIn("CodexOrchestration.Route.ps1", source)

    def test_legacy_adapter_preserves_exact_summary_and_task_then_cleans_temp_file(self) -> None:
        task = "한글 첫 줄\nquotes ' \" and metacharacters `;&|$()"
        temp_root = self.root / "controller-temp"
        temp_root.mkdir()
        environment = {"TEMP": str(temp_root), "TMP": str(temp_root)}

        completed = self.run_route(
            ("worker", "reviewer"), task_prompt=task, environment=environment
        )

        payload = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(payload["success"])
        self.assertEqual(payload["base_route"], ["worker", "reviewer"])
        captured = self.root.joinpath(
            "work", "route-output", "dispatch-01-worker", "captured-prompt.txt"
        ).read_text(encoding="utf-8-sig")
        self.assertIn(task, captured)
        self.assertEqual(list(temp_root.iterdir()), [])
        self.assertFalse(self.root.joinpath("controller-temp-owned").exists())

    def test_legacy_adapter_preserves_component_whitespace_normalization(self) -> None:
        completed = self.run_route(("worker", " reviewer"))

        payload = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(payload["base_route"], ["worker", "reviewer"])

    def test_legacy_adapter_fails_setup_when_reviewer_schema_is_missing(self) -> None:
        schema = self.root / "schemas" / "reviewer-output.schema.json"
        schema.unlink()

        completed = self.run_route(("runner",))

        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout, "")

    def test_cmd_launcher_path_metacharacters_are_never_interpreted(self) -> None:
        malicious_bin = self.root / "launcher & mkdir INJECTED_TODO9_QA & rem"
        malicious_bin.mkdir()
        shutil.copy2(self.bin_dir / "codex.cmd", malicious_bin / "codex.cmd")
        marker = self.root / "INJECTED_TODO9_QA"
        path = os.pathsep.join(
            (str(malicious_bin), str(Path(sys.executable).parent), os.environ["PATH"])
        )

        completed = self.run_route(
            ("runner",),
            output_directory=self.root / "work" / "metachar-launcher",
            environment={"PATH": path},
        )

        payload = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(payload["success"])
        self.assertFalse(marker.exists(), "cmd.exe interpreted metacharacters from the launcher path")

    def test_cmd_never_expands_metacharacters_from_workspace_or_output_paths(self) -> None:
        marker = self.root / "INJECTED_F2_PATH"
        payload = '" & mkdir INJECTED_F2_PATH & rem "'
        output = self.root / "work" / "%F2_OUTPUT_PAYLOAD%"

        completed = self.run_route(
            ("runner",),
            output_directory=output,
            environment={"F2_OUTPUT_PAYLOAD": payload},
        )

        summary = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(summary["success"])
        self.assertFalse(marker.exists(), "cmd.exe expanded a metacharacter-bearing path")

    def test_cmd_never_expands_metacharacters_from_workspace_path(self) -> None:
        marker = self.root / "INJECTED_F2_WORKSPACE"
        workspace = self.root / "%F2_WORKSPACE_PAYLOAD%"
        workspace.mkdir()
        shutil.copytree(self.root / ".codex", workspace / ".codex")
        shutil.copytree(self.root / "schemas", workspace / "schemas")
        payload = '" & mkdir INJECTED_F2_WORKSPACE & rem "'

        completed = self.run_route(
            ("runner",),
            workspace=workspace,
            environment={"F2_WORKSPACE_PAYLOAD": payload},
        )

        summary = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(summary["success"])
        self.assertFalse(marker.exists(), "cmd.exe expanded a metacharacter-bearing workspace")

    def test_orchestrated_adapter_uses_canonical_route_and_scope(self) -> None:
        runtime = self.root / "exec"
        shutil.copy2(RUNTIME_STUB, runtime)
        shutil.copytree(CANONICAL, self.root / "canonical")
        self.bin_dir.joinpath("codex.cmd").write_text(
            f'@"{sys.executable}" "{runtime}" %*\n', encoding="utf-8"
        )
        with tempfile.TemporaryDirectory() as raw_output:
            output = Path(raw_output) / "canonical-output"
            completed = self.run_route(
                ("orchestrated",), output_directory=output, research_scope="web"
            )

            payload = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(payload["route_version"], "orchestrated-v1")
            self.assertEqual(payload["exit_code"], 0)
            self.assertEqual(len(payload["dispatches"]), 6)
            prompt = output.joinpath("dispatch-01", "captured-prompt.txt").read_text(
                encoding="utf-8"
            )
            self.assertIn('"research_scope":"web"', prompt)


if __name__ == "__main__":
    import unittest

    unittest.main()
