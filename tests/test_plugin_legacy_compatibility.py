from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.plugin_legacy_test_support import RecordingInvoker, SCRIPTS, role_catalog
from tests.wrapper_test_support import ROOT, WrapperTestCase


STUB = ROOT / "tests" / "fixtures" / "legacy_codex_stub.py"
REAL_STUB = ROOT / "tests" / "fixtures" / "codex_stub.py"


class LegacyVerifierBlockerTests(unittest.TestCase):
    def test_explicit_config_replaces_workspace_source_for_python_legacy(self) -> None:
        from orchestration_legacy import load_python_legacy_role_catalog

        # Given: workspace changes model while explicit changes only effort.
        with tempfile.TemporaryDirectory() as raw_root:
            workspace = Path(raw_root)
            workspace.joinpath(".codex-orchestration.toml").write_text(
                '[roles.runner]\nmodel = "workspace-model"\n', encoding="utf-8"
            )
            explicit = workspace / "explicit.toml"
            explicit.write_text(
                '[roles.runner]\nreasoning_effort = "high"\n', encoding="utf-8"
            )

            # When: Python legacy selects an explicit config source.
            explicit_catalog = load_python_legacy_role_catalog(workspace, explicit)
            workspace_catalog = load_python_legacy_role_catalog(workspace, None)

            # Then: explicit replaces workspace, while workspace is used when explicit is absent.
            self.assertEqual(explicit_catalog.runner.model, "gpt-5.6-luna")
            self.assertEqual(explicit_catalog.runner.reasoning_effort, "high")
            self.assertEqual(workspace_catalog.runner.model, "workspace-model")

    def test_powershell_route_parser_trims_components_but_remains_case_sensitive(self) -> None:
        from orchestration_config import RoleName
        from orchestration_legacy import LegacyRouteError, parse_powershell_legacy_route

        # Given/When: the PowerShell spelling contains component whitespace.
        parsed = parse_powershell_legacy_route("worker, reviewer")

        # Then: trimming is accepted, while empty and case variants remain invalid.
        self.assertEqual(parsed, (RoleName.WORKER, RoleName.REVIEWER))
        for invalid in ("worker,,reviewer", "Worker,reviewer", "worker,REVIEWER"):
            with self.subTest(invalid=invalid), self.assertRaises(LegacyRouteError):
                parse_powershell_legacy_route(invalid)

    def test_python_legacy_success_does_not_require_rollout_telemetry(self) -> None:
        from orchestration_legacy import LegacyRequest, run_python_legacy
        from orchestration_session_types import CodexExecutable

        # Given: a child that exits zero, writes final output, but creates no rollout.
        with tempfile.TemporaryDirectory() as raw_root:
            root = Path(raw_root)
            request = LegacyRequest(
                ROOT, root / "output", "runner", "Telemetry-free task",
                CodexExecutable(sys.executable, (str(STUB),)), 10,
            )

            # When: the dedicated Python legacy invoker runs it.
            with patch.dict(os.environ, {"CODEX_HOME": str(root / "empty-home")}):
                result = run_python_legacy(request, role_catalog())

            # Then: child exit alone establishes legacy route success.
            self.assertEqual(result.exit_code, 0)
            self.assertEqual(result.dispatches[0].exit_code, 0)

    def test_legacy_prompt_profiles_match_original_bytes(self) -> None:
        from orchestration_legacy import LegacyRequest, run_powershell_legacy, run_python_legacy
        from orchestration_process import build_prompt
        from orchestration_session_types import CodexExecutable

        task = "Exact task bytes\n$() ; 한글"
        with tempfile.TemporaryDirectory() as raw_root:
            root = Path(raw_root)
            request = LegacyRequest(
                ROOT, root / "python", "runner", task,
                CodexExecutable(sys.executable, (str(STUB),)), 10,
            )

            # When: Python invokes the real stub and PowerShell builds its first session prompt.
            python_result = run_python_legacy(request, role_catalog())
            recorder = RecordingInvoker()
            run_powershell_legacy(
                LegacyRequest(ROOT, root / "powershell", "runner", task, request.codex_executable),
                role_catalog(), ROOT / "schemas" / "reviewer-output.schema.json", recorder,
            )

            # Then: neither legacy profile contains canonical Stage labels.
            python_prompt = Path(python_result.dispatches[0].output, "captured-prompt.txt").read_text(encoding="utf-8")
            self.assertEqual(python_prompt, f"Act only as runner.\n\nOriginal task:\n{task}\n")
            captured_argv = json.loads(
                Path(python_result.dispatches[0].output, "captured-argv.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                captured_argv,
                ["exec", "--cd", str(ROOT), "--strict-config", "--color", "never", "--json", "--model", "model-runner", "--sandbox", "read-only", "-c", 'model_reasoning_effort="high"', "--output-last-message", str(Path(python_result.dispatches[0].output, "final.txt")), "-"],
            )
            powershell_prompt = build_prompt(recorder.requests[0])
            self.assertEqual(
                powershell_prompt,
                "\n".join(
                    (
                        "Do not spawn or use subagents. Act only as the requested role.",
                        "Instructions for runner.", "", "Original task:", task, "",
                        "Upstream context:", "None.", "",
                    )
                ),
            )
            self.assertNotIn("Stage:", powershell_prompt)


class PowerShellPromptDifferentialTests(WrapperTestCase):
    def test_powershell_profile_prompt_bytes_equal_current_powershell_wrapper(self) -> None:
        from orchestration_legacy import (
            LegacyRequest,
            load_powershell_role_catalog,
            run_powershell_legacy,
        )
        from orchestration_session import invoke_role_session
        from orchestration_session_types import CodexExecutable

        # Given: the same real native contract, workspace, task, and executable stub.
        task = "Compare exact PowerShell prompt bytes."
        wrapper_output = self.root / "work" / "wrapper-prompt"
        profile_output = self.root / "work" / "profile-prompt"
        wrapper = self.run_role_session(
            role="runner", task_prompt=task, output_directory=wrapper_output
        )
        self.assertEqual(wrapper.returncode, 0, wrapper.stdout + wrapper.stderr)

        # When: the new PowerShell legacy profile runs the same role session.
        request = LegacyRequest(
            self.root,
            profile_output,
            "runner",
            task,
            CodexExecutable(sys.executable, (str(REAL_STUB),)),
            30,
        )
        with patch.dict(os.environ, {"CODEX_HOME": str(self.codex_home)}):
            result = run_powershell_legacy(
                request,
                load_powershell_role_catalog(self.root),
                self.root / "schemas" / "reviewer-output.schema.json",
                invoke_role_session,
            )

        # Then: captured stdin bytes are identical, including newline boundaries.
        self.assertTrue(result.success)
        profile_bytes = (profile_output / "dispatch-01-runner" / "captured-prompt.txt").read_bytes()
        wrapper_bytes = (wrapper_output / "captured-prompt.txt").read_bytes()
        profile_text = profile_bytes.decode("utf-8-sig")
        wrapper_text = wrapper_bytes.decode("utf-8-sig")
        self.assertEqual(
            profile_text.encode("utf-8"),
            wrapper_text.encode("utf-8"),
            f"profile={len(profile_text)} wrapper={len(wrapper_text)}",
        )


if __name__ == "__main__":
    unittest.main()
