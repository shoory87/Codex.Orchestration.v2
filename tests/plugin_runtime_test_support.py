from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TypedDict


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codex-orchestration"
STUB = ROOT / "tests" / "fixtures" / "plugin_runtime_codex_stub.py"
INTERCEPTOR = ROOT / "tests" / "fixtures" / "plugin_runtime_codex_interceptor.js"
ROLE_TUPLES = {
    "deep-reasoner": ("gpt-5.6-sol", "xhigh", "read-only"),
    "worker": ("gpt-5.6-terra", "medium", "workspace-write"),
    "runner": ("gpt-5.6-luna", "low", "read-only"),
    "reviewer": ("gpt-5.6-terra", "high", "read-only"),
}


class RouteSummary(TypedDict):
    success: bool
    base_route: list[str]
    actual_route: list[str]
    recovery_count: int
    failure: str
    workspace: str
    output_directory: str
    events: str
    diagnostics: str
    final: str
    dispatches: str
    route_summary: str


class CapturedInvocation(TypedDict):
    arguments: list[str]
    model: str
    reasoning_effort: str
    sandbox: str
    output_schema: str
    output_last_message: str
    thread_id: str
    interceptor_executable: str
    protected_environment: dict[str, bool]


class PluginRuntimeTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.node_directory = tempfile.TemporaryDirectory()
        node_path = shutil.which("node")
        if node_path is None:
            raise RuntimeError("Node is required for the portable fake Codex executable")
        cls.bin_directory = Path(cls.node_directory.name) / "bin"
        cls.bin_directory.mkdir()
        command = cls.bin_directory / ("codex.exe" if os.name == "nt" else "codex")
        shutil.copy2(node_path, command)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.node_directory.cleanup()

    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.installed_plugin = self.root / "installed" / "codex-orchestration"
        shutil.copytree(PLUGIN, self.installed_plugin)
        self.runtime = (
            self.installed_plugin
            / "skills"
            / "codex-orchestrator"
            / "scripts"
            / "run_orchestration.py"
        )
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.non_repository_cwd = self.root / "outside-repository"
        self.non_repository_cwd.mkdir()
        self.artifact_parent = self.root / "controller-artifacts"
        self.artifact_parent.mkdir()
        self.codex_home = self.root / "codex-home"
        self.codex_home.mkdir()
        (self.codex_home / "sessions").mkdir()

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def run_runtime(
        self,
        route: str,
        *,
        output_name: str,
        environment: dict[str, str] | None = None,
        role_config: Path | None = None,
        output_directory: Path | None = None,
        workspace: Path | None = None,
        controller_cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        requested_output = output_directory or self.artifact_parent / output_name
        requested_workspace = workspace or self.workspace
        command = [
            sys.executable,
            str(self.runtime),
            "--workspace",
            str(requested_workspace),
            "--route",
            route,
            "--task",
            "Complete the bounded fixture task.",
            "--output-directory",
            str(requested_output),
        ]
        if role_config is not None:
            command.extend(("--role-config", str(role_config)))
        process_environment = os.environ.copy()
        process_environment["PATH"] = str(self.bin_directory) + os.pathsep + process_environment["PATH"]
        process_environment["CODEX_HOME"] = str(self.codex_home)
        process_environment["NODE_OPTIONS"] = f"--require={INTERCEPTOR}"
        process_environment["PLUGIN_RUNTIME_PYTHON"] = sys.executable
        process_environment["PLUGIN_RUNTIME_STUB"] = str(STUB)
        if environment is not None:
            process_environment.update(environment)
        return subprocess.run(
            command,
            check=False,
            cwd=controller_cwd or self.non_repository_cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=process_environment,
        )

    def summary(self, process: subprocess.CompletedProcess[str]) -> RouteSummary:
        self.assertTrue(process.stdout.strip(), process.stderr)
        return json.loads(process.stdout)

    def assert_success_summary(self, process: subprocess.CompletedProcess[str]) -> RouteSummary:
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        summary = self.summary(process)
        self.assertIn("success", summary)
        self.assertTrue(summary["success"])
        return summary

    def assert_failed_summary(self, process: subprocess.CompletedProcess[str]) -> RouteSummary:
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)
        summary = self.summary(process)
        self.assertIn("success", summary)
        self.assertFalse(summary["success"])
        self.assertTrue(summary["failure"])
        self.assertTrue(Path(summary["route_summary"]).is_file())
        return summary

    def assert_failure_artifacts(self, process: subprocess.CompletedProcess[str]) -> RouteSummary:
        summary = self.assert_failed_summary(process)
        artifacts = {
            field: Path(summary[field])
            for field in ("events", "diagnostics", "final", "dispatches", "route_summary")
        }
        self.assertTrue(all(path.is_file() for path in artifacts.values()))
        self.assertEqual(json.loads(artifacts["route_summary"].read_text(encoding="utf-8")), summary)
        self.assertFalse(artifacts["events"].read_text(encoding="utf-8").strip())
        self.assertFalse(artifacts["dispatches"].read_text(encoding="utf-8").strip())
        return summary

    def captured_invocations(self) -> list[CapturedInvocation]:
        capture_directory = self.codex_home / "captures"
        if not capture_directory.is_dir():
            return []
        return [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(capture_directory.glob("*.json"))
        ]

    def run_runtime_module(self, source: str) -> subprocess.CompletedProcess[str]:
        scripts = self.installed_plugin / "skills" / "codex-orchestrator" / "scripts"
        return subprocess.run(
            [sys.executable, "-c", source, str(scripts)],
            check=False,
            cwd=self.non_repository_cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )

    def write_stale_rollout(self, thread_id: str, role: str) -> None:
        model, effort, sandbox = ROLE_TUPLES[role]
        session_directory = self.codex_home / "sessions" / "2025" / "01" / "01"
        session_directory.mkdir(parents=True)
        records = (
            {
                "timestamp": "2025-01-01T00:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": thread_id,
                    "session_id": thread_id,
                    "cwd": str(self.workspace),
                    "source": "exec",
                    "is_ephemeral": False,
                },
            },
            {
                "timestamp": "2025-01-01T00:00:00Z",
                "type": "turn_context",
                "payload": {
                    "model": model,
                    "effort": effort,
                    "sandbox_policy": {"type": sandbox},
                },
            },
            {
                "timestamp": "2025-01-01T00:00:00Z",
                "type": "event_msg",
                "payload": {"type": "task_complete"},
            },
        )
        session_directory.joinpath(f"rollout-{thread_id}.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
