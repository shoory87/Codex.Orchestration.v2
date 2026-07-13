from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_plugin_runtime_cli import CopiedPluginCase


SCRIPT_DIRECTORY = (
    Path(__file__).resolve().parents[1]
    / "plugins"
    / "codex-orchestration-v2"
    / "skills"
    / "codex-orchestrator-v2"
    / "scripts"
)
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

from orchestration_executable import (  # noqa: E402
    ExecutableResolutionError,
    _simple_launcher,
    resolve_codex_executable,
)


class PluginRuntimeBatchSecurityTests(CopiedPluginCase):
    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_canonical_public_route_maps_unresolved_batch_to_typed_session_failure(self) -> None:
        scripts = self.plugin / "skills" / "codex-orchestrator-v2" / "scripts"
        output = self.root / "canonical-unresolved-batch"
        code = (
            "import runpy,sys; sys.path.insert(0,sys.argv[1]); "
            "import orchestration_engine; "
            "from orchestration_session_types import CodexExecutable; "
            "orchestration_engine.resolve_codex_executable="
            "lambda:CodexExecutable('codex.cmd',(),windows_batch='codex.cmd'); "
            "sys.argv=[sys.argv[2],*sys.argv[3:]]; "
            "runpy.run_path(sys.argv[0],run_name='__main__')"
        )

        completed = subprocess.run(
            (
                sys.executable,
                "-c",
                code,
                str(scripts),
                str(self.entrypoint),
                "--workspace",
                str(self.workspace),
                "--route",
                "orchestrated",
                "--task",
                "Bounded task",
                "--output-directory",
                str(output),
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            timeout=20,
            check=False,
            env=self.environment,
            cwd=self.root,
        )

        payload = json.loads(completed.stdout)
        manifest = json.loads((output / "run-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(completed.returncode, 10, completed.stderr)
        self.assertEqual(payload["exit_code"], 10)
        self.assertIn("batch launchers must be resolved before invocation", payload["failure"])
        self.assertEqual(manifest["failure"], payload["failure"])
        self.assertNotIn("NameError", completed.stdout + completed.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_public_cli_rejects_cmd_host_hidden_behind_simple_launcher(self) -> None:
        self.root.joinpath("codex.exe").unlink()
        self.root.joinpath("codex.cmd").write_text(
            "@cmd.exe /d /s /c echo harmless %*\n",
            encoding="utf-8",
        )
        marker = self.root / "RESOLVER_SHELL_MARKER"
        config = self.root / "shell-host.toml"
        model = f'harmless & mkdir "{marker}" & rem'
        config.write_text(
            "[roles.runner]\nmodel = " + json.dumps(model) + "\n",
            encoding="utf-8",
        )
        output = self.root / "shell-host-output"

        completed = self.invoke(
            "orchestrated",
            output,
            extra=("--role-config", str(config)),
            environment={**self.environment, "PATH": str(self.root)},
        )

        self.assert_terminal_failure(completed, 70, output)
        self.assertFalse(marker.exists(), "the model value reached cmd.exe syntax parsing")

    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_unsupported_launchers_fail_closed_for_canonical_and_legacy_routes(self) -> None:
        self.root.joinpath("codex.exe").unlink()
        cases = {
            "unresolved": "@missing-native-transport.exe %*\n",
            "multiline": "@echo off\r\npython.exe fixture.py %*\r\n",
        }
        for name, content in cases.items():
            for route in ("orchestrated", "runner"):
                with self.subTest(name=name, route=route):
                    self.root.joinpath("codex.cmd").write_text(content, encoding="utf-8")
                    output = self.root / f"{name}-{route}"
                    completed = self.invoke(
                        route,
                        output,
                        environment={**self.environment, "PATH": str(self.root)},
                    )
                    if route == "orchestrated":
                        self.assert_terminal_failure(completed, 70, output)
                    else:
                        self.assertEqual(completed.returncode, 70, completed.stderr)
                        self.assertEqual(completed.stdout, "")
                        self.assertEqual(completed.stderr, "")

    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_simple_launcher_rejects_shell_hosts_and_nested_batch_variants(self) -> None:
        nested_cmd = self.root / "nested.CmD"
        nested_bat = self.root / "nested.BAT"
        nested_cmd.write_text("@echo nested\n", encoding="utf-8")
        nested_bat.write_text("@echo nested\n", encoding="utf-8")
        cases = {
            "cmd-case": "@CmD.ExE /d /s /c echo harmless %*",
            "cmd-quoted-path": '@"C:\\Windows\\System32\\CMD.EXE" /c echo harmless %*',
            "command-com": "@CoMmAnD.CoM /c echo harmless %*",
            "powershell-case": "@PoWeRsHeLl.ExE -Command echo harmless %*",
            "powershell-quoted-path": (
                '@"C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\POWERSHELL.EXE" '
                "-Command echo harmless %*"
            ),
            "pwsh-extensionless": "@PwSh -Command echo harmless %*",
            "pwsh-quoted-path": (
                '@"C:\\Program Files\\PowerShell\\7\\PWSH.EXE" '
                "-Command echo harmless %*"
            ),
            "nested-cmd": f'@"{nested_cmd}" %*',
            "nested-bat": f'@"{nested_bat}" %*',
        }

        for name, content in cases.items():
            with self.subTest(name=name):
                launcher = self.root / f"{name}.cmd"
                launcher.write_text(content + "\n", encoding="utf-8")
                with self.assertRaises(ExecutableResolutionError):
                    _simple_launcher(launcher)

    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_shell_host_launcher_falls_through_to_later_path_native(self) -> None:
        self.root.joinpath("codex.exe").unlink()
        self.root.joinpath("codex.cmd").write_text(
            "@cmd.exe /d /s /c echo harmless %*\n",
            encoding="utf-8",
        )
        native = self.root / "later-native"
        native.mkdir()
        os.link(sys.executable, native / "codex.exe")
        search_path = os.pathsep.join((str(self.root), str(native)))

        with patch.dict(os.environ, {"PATH": search_path}):
            executable = resolve_codex_executable()

        self.assertEqual(Path(executable.command).resolve(), (native / "codex.exe").resolve())
        self.assertEqual(executable.prefix, ())

    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_supported_native_npm_and_quoted_python_transports_remain_direct(self) -> None:
        sibling_launcher = self.root / "sibling" / "codex.cmd"
        sibling_launcher.parent.mkdir()
        sibling_launcher.write_text("@cmd.exe /c unsafe %*\n", encoding="utf-8")
        os.link(sys.executable, sibling_launcher.with_suffix(".exe"))
        def sibling_lookup(command: str) -> str | None:
            if command == "codex":
                return str(sibling_launcher)
            return command if Path(command).is_file() else None

        with patch("orchestration_executable.shutil.which", side_effect=sibling_lookup):
            sibling = resolve_codex_executable()
        self.assertEqual(Path(sibling.command).resolve(), sibling_launcher.with_suffix(".exe").resolve())
        self.assertEqual(sibling.prefix, ())

        npm_root = self.root / "npm"
        npm_script = npm_root / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        npm_script.parent.mkdir(parents=True)
        npm_script.write_text("// fixture\n", encoding="utf-8")
        npm_launcher = npm_root / "codex.cmd"
        npm_launcher.write_text("@echo official npm shape fixture\n", encoding="utf-8")
        os.link(sys.executable, npm_root / "node.exe")
        def npm_lookup(command: str) -> str | None:
            if command == "codex":
                return str(npm_launcher)
            return command if Path(command).is_file() else None

        with patch("orchestration_executable.shutil.which", side_effect=npm_lookup):
            npm = resolve_codex_executable()
        self.assertEqual(Path(npm.command).resolve(), (npm_root / "node.exe").resolve())
        self.assertEqual(npm.prefix, (str(npm_script),))

        script = self.root / "fixture with spaces.py"
        script.write_text("raise SystemExit(0)\n", encoding="utf-8")
        quoted_launcher = self.root / "quoted-python.cmd"
        quoted_launcher.write_text(
            f'@"{sys.executable}" "{script}" %*\n',
            encoding="utf-8",
        )
        quoted = _simple_launcher(quoted_launcher)
        self.assertEqual(Path(quoted.command).resolve(), Path(sys.executable).resolve())
        self.assertEqual(quoted.prefix, (str(script),))

    @unittest.skipUnless(os.name == "nt", "Windows launcher boundary regression")
    def test_non_native_path_launcher_is_rejected_before_invocation(self) -> None:
        # Given: PATH resolves Codex to a PowerShell script rather than a native binary.
        launcher = self.root / "codex.ps1"
        launcher.write_text("Write-Output unsafe\n", encoding="utf-8")

        # When/Then: resolution fails closed instead of returning a shell-host path.
        with patch("orchestration_executable.shutil.which", return_value=str(launcher)):
            with self.assertRaises(ExecutableResolutionError):
                resolve_codex_executable()

    @unittest.skipUnless(os.name == "nt", "Windows batch boundary regression")
    def test_public_role_config_values_remain_data_at_batch_boundary(self) -> None:
        self.root.joinpath("codex.exe").unlink()
        self.root.joinpath("codex.cmd").write_text(
            f'@"{sys.executable}" "{self.workspace / "exec"}" %*\n',
            encoding="utf-8",
        )
        marker = self.workspace / "QA_QUOTE_MARKER"
        values = (
            'safe" & mkdir "QA_QUOTE_MARKER" & rem "',
            "spaces & pipe | caret ^ percent % bang !",
            'embedded "quoted value" remains one argument',
        )

        for index, model in enumerate(values):
            with self.subTest(model=model):
                config = self.root / f"adversarial-{index}.toml"
                config.write_text(
                    "[roles.runner]\nmodel = " + json.dumps(model) + "\n",
                    encoding="utf-8",
                )
                output = self.workspace / f"out-{index}"
                capture = self.root / f"captured-{index}.json"

                completed = self.invoke(
                    "runner",
                    output,
                    extra=("--role-config", str(config)),
                    environment={
                        **self.environment,
                        "PATH": str(self.root),
                        "CAPTURE": str(capture),
                    },
                )

                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertFalse(marker.exists(), "role-config model executed at cmd boundary")
                captured = json.loads(capture.read_text(encoding="utf-8"))
                self.assertEqual(captured[captured.index("--model") + 1], model)

if __name__ == "__main__":
    unittest.main()
