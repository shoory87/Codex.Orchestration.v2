from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-orchestration-v2"
CANONICAL = ROOT / "tests" / "fixtures" / "orchestrated" / "canonical"
STUB = ROOT / "tests" / "fixtures" / "runtime_cli_stub.py"
ROUTES = ("runner", "worker,reviewer", "deep-reasoner,worker,reviewer", "orchestrated")


class CopiedPluginCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.plugin = self.root / "installed-plugin"
        shutil.copytree(PLUGIN, self.plugin)
        self.entrypoint = (
            self.plugin / "skills" / "codex-orchestrator-v2" / "scripts" / "run_orchestration.py"
        )
        self.workspace = self.root / "target"
        self.workspace.mkdir()
        shutil.copy2(STUB, self.workspace / "exec")
        shutil.copytree(CANONICAL, self.workspace / "canonical")
        binary = self.root / ("codex.exe" if os.name == "nt" else "codex")
        os.link(sys.executable, binary)
        if os.name == "nt":
            for library in Path(sys.executable).parent.glob("*.dll"):
                os.link(library, self.root / library.name)
            self.root.joinpath("pyvenv.cfg").write_text(
                f"home = {Path(sys.executable).parent}\n"
                "include-system-site-packages = false\n"
                f"version = {sys.version.split()[0]}\n"
                f"executable = {sys.executable}\n",
                encoding="utf-8",
            )
        self.environment = os.environ.copy()
        self.environment["PATH"] = os.pathsep.join((str(self.root), self.environment["PATH"]))
        self.environment["CODEX_HOME"] = str(self.root / "codex-home")

    def invoke(
        self,
        route: str,
        output: Path,
        task_arguments: tuple[str, ...] = ("--task", "Bounded task"),
        extra: tuple[str, ...] = (),
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (
                sys.executable,
                str(self.entrypoint),
                "--workspace",
                str(self.workspace),
                "--route",
                route,
                *task_arguments,
                "--output-directory",
                str(output),
                *extra,
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
            timeout=20,
            check=False,
            env=environment or self.environment,
            cwd=self.root,
        )

    def assert_terminal_failure(
        self, completed: subprocess.CompletedProcess[str], exit_code: int, output: Path
    ) -> None:
        payload = json.loads(completed.stdout)
        failure = "user cancellation" if exit_code == 130 else "internal controller failure"
        expected = {"route_version": "orchestrated-v1", "success": False, "exit_code": exit_code, "output_directory": str(output.resolve()), "final": str(output.resolve() / "final.txt"), "manifest": str(output.resolve() / "run-manifest.json"), "failure": failure, "dispatches": []}
        self.assertEqual(completed.returncode, exit_code, completed.stderr)
        self.assertEqual(completed.stdout, json.dumps(expected, separators=(",", ":")) + "\n")
        self.assertEqual(completed.stderr, "")
        self.assertEqual(payload, expected)


class PluginRuntimeCliTests(CopiedPluginCase):
    def test_help_exposes_exact_routes_and_task_sources_outside_repository(self) -> None:
        # Given/When: only a copied plugin is invoked from outside the repository.
        completed = subprocess.run(
            (sys.executable, str(self.entrypoint), "--help"),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            cwd=self.root,
        )

        # Then: all four exact routes and both exclusive task sources are public.
        self.assertEqual(completed.returncode, 0, completed.stderr)
        for route in ROUTES:
            self.assertIn(route, completed.stdout)
        self.assertIn("--task-file", completed.stdout)
        self.assertIn("--research-scope", completed.stdout)

    def test_copied_plugin_executes_all_four_routes_with_contract_outputs(self) -> None:
        for route in ROUTES:
            with self.subTest(route=route):
                # Given: an executable native stub and one fresh route output.
                output = self.root / f"output-{route.replace(',', '-')}"

                # When: the copied CLI executes the route.
                completed = self.invoke(route, output)

                # Then: stdout is one JSON object and artifacts match the profile.
                payload = json.loads(completed.stdout)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                if route == "orchestrated":
                    self.assertEqual(payload["route_version"], "orchestrated-v1")
                    self.assertEqual(len(payload["dispatches"]), 6)
                    self.assertTrue(Path(payload["manifest"]).is_file())
                    self.assertTrue(Path(payload["final"]).read_text(encoding="utf-8").strip())
                else:
                    self.assertEqual(set(payload), {"dispatches"})
                    self.assertEqual([item["role"] for item in payload["dispatches"]], route.split(","))

    def test_orchestrated_recovery_and_research_policies_use_the_copied_engine(self) -> None:
        for scope in ("local", "web"):
            with self.subTest(scope=scope):
                output = self.root / f"recovery-{scope}"
                environment = {**self.environment, "RUNTIME_STUB_RECOVER": "1"}

                completed = self.invoke(
                    "orchestrated", output, extra=("--research-scope", scope), environment=environment
                )

                payload = json.loads(completed.stdout)
                prompt = output.joinpath("dispatch-01", "captured-prompt.txt").read_text(encoding="utf-8")
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(len(payload["dispatches"]), 8)
                self.assertIn(f'"research_scope":"{scope}"', prompt)

    def test_legacy_child_failure_keeps_exact_exit_and_dispatch_artifact(self) -> None:
        environment = {**self.environment, "RUNTIME_STUB_EXIT": "9"}
        output = self.root / "legacy-child-failure"

        completed = self.invoke("worker,reviewer", output, environment=environment)

        payload = json.loads(completed.stdout)
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertEqual([item["role"] for item in payload["dispatches"]], ["worker"])
        self.assertTrue(output.joinpath("dispatch-01-worker", "final.txt").is_file())

    def test_korean_no_bom_task_file_round_trips_through_stdin(self) -> None:
        # Given: strict UTF-8 Korean task bytes without a BOM.
        task = "한글 작업과 ; $(셸 아님) 문자열을 그대로 보존하세요.\n"
        task_file = self.root / "task.txt"
        task_file.write_bytes(task.encode("utf-8"))
        output = self.root / "korean-output"

        # When: the orchestrated route consumes the file.
        completed = self.invoke("orchestrated", output, ("--task-file", str(task_file)))

        # Then: the original text appears as JSON data in the first stdin prompt.
        self.assertEqual(completed.returncode, 0, completed.stderr)
        prompt = output.joinpath("dispatch-01", "captured-prompt.txt").read_text(encoding="utf-8")
        self.assertIn(task.rstrip("\n"), prompt)

    def test_task_source_and_utf8_failures_are_usage_errors_without_dispatch(self) -> None:
        cases = ((b"\xef\xbb\xbfTask", "BOM"), (b"\xff", "strict UTF-8"), (b" \n", "nonblank"))
        for index, (content, marker) in enumerate(cases):
            with self.subTest(marker=marker):
                task_file = self.root / f"bad-{index}.txt"
                task_file.write_bytes(content)
                output = self.root / f"bad-output-{index}"
                completed = self.invoke("orchestrated", output, ("--task-file", str(task_file)))
                self.assertEqual(completed.returncode, 2)
                self.assertIn(marker, completed.stderr)
                self.assertFalse(output.exists())

    def test_orchestrated_rejects_workspace_and_nonempty_outputs_before_dispatch(self) -> None:
        contained = self.workspace / "inside"
        nonempty = self.root / "nonempty"
        nonempty.mkdir()
        nonempty.joinpath("stale.txt").write_text("stale", encoding="utf-8")
        for output in (self.workspace, contained, nonempty):
            with self.subTest(output=output):
                completed = self.invoke("orchestrated", output)
                payload = json.loads(completed.stdout)
                self.assertEqual(completed.returncode, 12)
                self.assertEqual(payload["dispatches"], [])

    def test_config_and_final_blocked_map_to_exact_public_exits(self) -> None:
        config = self.root / "bad.toml"
        config.write_text('[roles.worker]\nmodel = ""\n', encoding="utf-8")
        invalid = self.invoke(
            "orchestrated", self.root / "config-output", extra=("--role-config", str(config))
        )
        blocked_environment = {**self.environment, "RUNTIME_STUB_FINAL_BLOCKED": "1"}
        blocked = self.invoke(
            "orchestrated", self.root / "blocked-output", environment=blocked_environment
        )

        self.assertEqual(invalid.returncode, 2, invalid.stderr)
        self.assertEqual(blocked.returncode, 13, blocked.stderr)
        self.assertEqual(json.loads(blocked.stdout)["exit_code"], 13)

    def test_both_or_neither_task_sources_are_usage_errors(self) -> None:
        task_file = self.root / "task.txt"
        task_file.write_text("Task", encoding="utf-8")
        base = (
            sys.executable, str(self.entrypoint), "--workspace", str(self.workspace),
            "--route", "orchestrated", "--output-directory", str(self.root / "unused"),
        )
        for task_arguments in ((), ("--task", "Task", "--task-file", str(task_file))):
            with self.subTest(arguments=task_arguments):
                completed = subprocess.run(
                    (*base, *task_arguments), capture_output=True, text=True,
                    timeout=10, check=False, cwd=self.root,
                )
                self.assertEqual(completed.returncode, 2)

    def test_missing_packaged_schema_is_config_error_without_output(self) -> None:
        # Given: an otherwise installable copy with one required schema removed.
        schema = self.plugin / "skills" / "codex-orchestrator-v2" / "references" / "schemas"
        schema.joinpath("initial-plan-v1.schema.json").unlink()
        output = self.root / "missing-schema-output"

        # When: orchestrated preflight checks packaged assets.
        completed = self.invoke("orchestrated", output)

        # Then: config exit 2 occurs before the run directory is claimed.
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(json.loads(completed.stdout)["dispatches"], [])
        self.assertFalse(output.exists())

    def test_missing_module_and_internal_fault_are_redacted_exit_70(self) -> None:
        scripts = self.plugin / "skills" / "codex-orchestrator-v2" / "scripts"
        controller = scripts / "orchestration_controller.py"
        controller.rename(scripts / "controller.missing")
        missing = self.invoke("orchestrated", self.root / "missing-module-output")
        controller = scripts / "controller.missing"
        controller.rename(scripts / "orchestration_controller.py")
        secret = "DO_NOT_DISCLOSE_INTERNAL_DETAIL"
        code = (
            "import runpy,sys; sys.path.insert(0,sys.argv[1]); import orchestration_engine; "
            f"orchestration_engine.execute=lambda request:(_ for _ in ()).throw(RuntimeError('{secret}')); "
            "sys.argv=[sys.argv[2],*sys.argv[3:]]; runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        internal = subprocess.run(
            (sys.executable, "-c", code, str(scripts), str(self.entrypoint),
             "--workspace", str(self.workspace), "--route", "orchestrated", "--task", "Task",
             "--output-directory", str(self.root / "internal-output")),
            capture_output=True, text=True, timeout=10, check=False, cwd=self.root,
        )

        self.assert_terminal_failure(missing, 70, self.root / "missing-module-output")
        self.assert_terminal_failure(internal, 70, self.root / "internal-output")
        self.assertNotIn(secret, internal.stdout + internal.stderr)

    def test_version_preflight_and_keyboard_interrupt_map_without_dispatch(self) -> None:
        scripts = self.plugin / "skills" / "codex-orchestrator-v2" / "scripts"
        common = (
            "--workspace", str(self.workspace), "--route", "orchestrated", "--task", "Task",
            "--output-directory", str(self.root / "interrupted-output"),
        )
        version_code = (
            "import runpy,sys; sys.version_info=(3,10,0); sys.argv=[sys.argv[1],*sys.argv[2:]]; "
            "runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        interrupted_code = (
            "import runpy,sys; sys.path.insert(0,sys.argv[1]); import orchestration_engine; "
            "orchestration_engine.execute=lambda request:(_ for _ in ()).throw(KeyboardInterrupt()); "
            "sys.argv=[sys.argv[2],*sys.argv[3:]]; runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        version = subprocess.run(
            (sys.executable, "-c", version_code, str(self.entrypoint), *common),
            capture_output=True, text=True, timeout=10, check=False, cwd=self.root,
        )
        interrupted = subprocess.run(
            (sys.executable, "-c", interrupted_code, str(scripts), str(self.entrypoint), *common),
            capture_output=True, text=True, timeout=10, check=False, cwd=self.root,
        )

        self.assertEqual(version.returncode, 2)
        self.assert_terminal_failure(interrupted, 130, self.root / "interrupted-output")
        self.assertFalse((self.root / "interrupted-output").exists())


if __name__ == "__main__":
    unittest.main()
