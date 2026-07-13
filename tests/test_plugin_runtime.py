from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from tests.plugin_runtime_test_support import PLUGIN, ROOT, ROLE_TUPLES, PluginRuntimeTestCase


VALID_ROUTES = (
    ("runner",),
    ("worker", "reviewer"),
    ("deep-reasoner", "worker", "reviewer"),
)


class PluginRuntimeTests(PluginRuntimeTestCase):
    def _directory_link(self, link: Path, target: Path) -> None:
        """Create a real symlink, with a Windows junction fallback for test coverage."""
        try:
            link.symlink_to(target, target_is_directory=True)
            return
        except OSError as error:
            if os.name != "nt":
                raise AssertionError(f"The test platform could not create a directory link: {error}") from error
        environment = os.environ.copy()
        environment["PLUGIN_RUNTIME_LINK"] = str(link)
        environment["PLUGIN_RUNTIME_TARGET"] = str(target)
        junction = subprocess.run(
            (
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:PLUGIN_RUNTIME_LINK -Target $env:PLUGIN_RUNTIME_TARGET | Out-Null",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        if junction.returncode != 0:
            raise AssertionError(f"The test platform could not create a directory link: {junction.stderr}")

    def _windows_junction_or_skip(self, link: Path, target: Path) -> None:
        """Create a real Windows junction or skip only when the host cannot do so."""
        if os.name != "nt":
            self.skipTest("This host cannot create a Windows junction.")
        environment = os.environ.copy()
        environment["PLUGIN_RUNTIME_LINK"] = str(link)
        environment["PLUGIN_RUNTIME_TARGET"] = str(target)
        junction = subprocess.run(
            (
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:PLUGIN_RUNTIME_LINK -Target $env:PLUGIN_RUNTIME_TARGET | Out-Null",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        if junction.returncode != 0:
            self.skipTest(f"This host cannot create a Windows junction: {junction.stderr}")
        attributes = getattr(link.lstat(), "st_file_attributes", 0)
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        self.assertTrue(attributes & reparse, "The fixture must be a real junction reparse point.")

    def test_accepts_only_the_three_exact_routes(self) -> None:
        for route in VALID_ROUTES:
            with self.subTest(route=route):
                summary = self.assert_success_summary(
                    self.run_runtime(
                        ",".join(route),
                        output_name="route-" + "-".join(route),
                    )
                )

                self.assertEqual(summary["base_route"], list(route))
                self.assertEqual(summary["actual_route"], list(route))

    def test_rejects_every_nonexact_route_before_dispatch(self) -> None:
        invalid_routes = ("", "worker", "reviewer", "reviewer,worker", "runner,reviewer")
        for index, route in enumerate(invalid_routes):
            with self.subTest(route=route):
                process = self.run_runtime(route, output_name=f"invalid-{index}")

                summary = self.assert_failure_artifacts(process)

                self.assertEqual(summary["base_route"], [])
                self.assertEqual(summary["actual_route"], [])
                self.assertFalse(self.captured_invocations())

    def test_invalid_workspace_returns_structured_failure_artifacts_without_dispatch(self) -> None:
        missing_workspace = self.root / "missing-workspace"
        summary = self.assert_failure_artifacts(
            self.run_runtime("runner", output_name="missing-workspace", workspace=missing_workspace)
        )

        self.assertEqual(summary["base_route"], ["runner"])
        self.assertEqual(summary["actual_route"], [])
        self.assertFalse(Path(summary["output_directory"]).is_relative_to(missing_workspace))
        self.assertFalse(self.captured_invocations())

    def test_unsafe_requested_artifact_paths_fall_back_to_external_failure_artifacts(self) -> None:
        reused = self.artifact_parent / "already-exists"
        reused.mkdir()
        cases = (
            ("inside", self.workspace / "inside-workspace"),
            ("reuse", reused),
            ("contains", self.root),
        )
        for name, requested_output in cases:
            with self.subTest(name=name):
                summary = self.assert_failure_artifacts(
                    self.run_runtime(
                        "runner",
                        output_name=f"unsafe-{name}",
                        output_directory=requested_output,
                    )
                )

                self.assertFalse(Path(summary["output_directory"]).is_relative_to(self.workspace))
                self.assertNotEqual(Path(summary["output_directory"]), requested_output)
                self.assertFalse(self.captured_invocations())

    def test_fallback_ignores_workspace_parent_and_precreated_marker(self) -> None:
        requested_output = self.workspace.parent
        attacker_marker = requested_output / ".codex-orchestration-failures"
        attacker_marker.mkdir()
        canary = attacker_marker / "canary.txt"
        canary.write_text("do-not-touch", encoding="utf-8")
        summary = self.assert_failure_artifacts(
            self.run_runtime(
                "runner",
                output_name="workspace-parent",
                output_directory=requested_output,
            )
        )
        failure_root = Path(summary["output_directory"])

        self.assertFalse(failure_root.is_relative_to(requested_output))
        self.assertEqual(canary.read_text(encoding="utf-8"), "do-not-touch")
        self.assertEqual(tuple(attacker_marker.iterdir()), (canary,))
        self.assertFalse(self.captured_invocations())

    def test_fallback_never_allocates_under_requested_system_temp_root(self) -> None:
        requested_output = Path(tempfile.gettempdir())
        process = self.run_runtime(
            "runner",
            output_name="requested-system-temp",
            output_directory=requested_output,
        )
        summary = self.summary(process)

        self.assertNotEqual(process.returncode, 0)
        self.assertFalse(summary["success"])
        if summary.get("artifacts_written") is False:
            self.assertIn("no artifact was written", summary["failure"].lower())
        else:
            self.assertFalse(Path(summary["output_directory"]).is_relative_to(requested_output))
        self.assertFalse(self.captured_invocations())

    def test_failure_parent_is_checked_before_first_atomic_allocation(self) -> None:
        source = f"""
import json
import shutil
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _runtime_paths as paths
workspace = Path({str(self.workspace)!r})
requested_output = Path(tempfile.gettempdir())
calls = []
original = paths.tempfile.mkdtemp
def tracked_mkdtemp(*args, **kwargs):
    calls.append(kwargs['dir'])
    return original(*args, **kwargs)
paths.tempfile.mkdtemp = tracked_mkdtemp
try:
    artifacts = paths.failure_artifacts(workspace, requested_output)
    print(json.dumps({{'calls': calls, 'root': str(artifacts.output_directory)}}))
finally:
    paths.tempfile.mkdtemp = original
    if 'artifacts' in locals():
        shutil.rmtree(artifacts.output_directory)
"""
        process = self.run_runtime_module(source)
        record = json.loads(process.stdout)
        requested_output = Path(tempfile.gettempdir())

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(record["calls"])
        self.assertTrue(all(not Path(path).is_relative_to(requested_output) for path in record["calls"]))
        self.assertFalse(Path(record["root"]).is_relative_to(requested_output))

    def test_all_overlapping_failure_parents_return_controlled_no_write_error(self) -> None:
        before_workspace = tuple(self.workspace.iterdir())
        before_output = tuple(self.artifact_parent.iterdir())
        source = f"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _runtime_paths as paths
workspace = Path({str(self.workspace)!r})
output = Path({str(self.artifact_parent)!r})
paths._failure_parent_candidates = lambda: (workspace, output)
try:
    paths.failure_artifacts(workspace, output)
except paths.RuntimeContractError as error:
    print(error)
    raise SystemExit(0)
raise SystemExit(1)
"""
        process = self.run_runtime_module(source)

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("no artifact was written", process.stdout.lower())
        self.assertNotIn("attributeerror", process.stdout.lower())
        self.assertEqual(tuple(self.workspace.iterdir()), before_workspace)
        self.assertEqual(tuple(self.artifact_parent.iterdir()), before_output)

    def test_copied_runtime_writes_external_artifacts_without_repository_resources(self) -> None:
        route = ("deep-reasoner", "worker", "reviewer")
        summary = self.assert_success_summary(
            self.run_runtime(
                ",".join(route),
                output_name="installed-copy",
                environment={
                    "CODEX_INTERNAL_ORIGINATOR_OVERRIDE": "parent-originator",
                    "CODEX_THREAD_ID": "parent-thread",
                    "CODEX_PERMISSION_PROFILE": "parent-profile",
                },
            )
        )
        artifacts = {
            field: Path(summary[field])
            for field in ("events", "diagnostics", "final", "dispatches", "route_summary")
        }
        events = [json.loads(line) for line in artifacts["events"].read_text(encoding="utf-8").splitlines()]
        dispatches = [
            json.loads(line)
            for line in artifacts["dispatches"].read_text(encoding="utf-8").splitlines()
        ]
        captured = self.captured_invocations()
        output_directory = Path(summary["output_directory"])

        self.assertEqual(summary["base_route"], list(route))
        self.assertEqual(summary["actual_route"], list(route))
        self.assertTrue(output_directory.is_relative_to(self.artifact_parent))
        self.assertFalse(output_directory.is_relative_to(self.workspace))
        self.assertEqual(json.loads(artifacts["route_summary"].read_text(encoding="utf-8")), summary)
        self.assertTrue(all(path.is_file() and path.is_relative_to(output_directory) for path in artifacts.values()))
        self.assertEqual([entry["requested_role"] for entry in dispatches], list(route))
        started_indices = [index for index, event in enumerate(events) if event["type"] == "thread.started"]
        started_threads = [events[index]["thread_id"] for index in started_indices]
        self.assertEqual(started_threads, [entry["thread_id"] for entry in dispatches])
        for dispatch_index, event_index in enumerate(started_indices):
            next_event_index = (
                started_indices[dispatch_index + 1]
                if dispatch_index + 1 < len(started_indices)
                else len(events)
            )
            segment = events[event_index:next_event_index]
            self.assertEqual(segment[0]["thread_id"], dispatches[dispatch_index]["thread_id"])
            self.assertTrue(any(event["type"] == "turn.completed" for event in segment))
        self.assertEqual(
            [(entry["model"], entry["reasoning_effort"], entry["sandbox"]) for entry in dispatches],
            [ROLE_TUPLES[role] for role in route],
        )
        self.assertEqual(
            [(entry["model"], entry["reasoning_effort"], entry["sandbox"]) for entry in captured],
            [ROLE_TUPLES[role] for role in route],
        )
        self.assertEqual([entry["thread_id"] for entry in captured], [entry["thread_id"] for entry in dispatches])
        self.assertTrue(all(not any(entry["protected_environment"].values()) for entry in captured))
        reviewer = captured[-1]
        reviewer_schema = Path(reviewer["output_schema"])
        copied_schema = (
            self.installed_plugin
            / "skills"
            / "codex-orchestrator"
            / "references"
            / "reviewer-output.schema.json"
        )
        schema = json.loads(copied_schema.read_text(encoding="utf-8"))
        self.assertEqual(reviewer_schema.resolve(), copied_schema.resolve())
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["required"], ["verdict", "summary", "findings"])
        self.assertEqual(schema["properties"]["verdict"]["enum"], ["approved", "changes_required"])
        self.assertFalse(str(reviewer_schema).startswith(str(ROOT)))
        self.assertFalse(str(reviewer_schema).startswith(str(PLUGIN)))

    def test_rejects_explicit_missing_role_config_without_spawning_codex(self) -> None:
        process = self.run_runtime(
            "runner",
            output_name="missing-role-config",
            role_config=self.root / "missing-role-config.toml",
        )

        self.assertNotEqual(process.returncode, 0)
        summary = self.summary(process)
        artifacts = {
            field: Path(summary[field])
            for field in ("events", "diagnostics", "final", "dispatches", "route_summary")
        }

        self.assertFalse(summary["success"])
        self.assertEqual(summary["base_route"], ["runner"])
        self.assertEqual(summary["actual_route"], [])
        self.assertIn("role-config", summary["failure"].lower())
        self.assertTrue(all(path.is_file() for path in artifacts.values()))
        self.assertFalse(artifacts["dispatches"].read_text(encoding="utf-8").strip())
        self.assertFalse(self.captured_invocations())

    def test_absent_implicit_config_uses_bundled_defaults(self) -> None:
        self.assertFalse((self.workspace / ".codex-orchestration.toml").exists())
        summary = self.assert_success_summary(
            self.run_runtime("runner", output_name="absent-implicit-config")
        )

        self.assertEqual(summary["actual_route"], ["runner"])

    def test_rejects_session_root_inside_or_containing_workspace_before_dispatch(self) -> None:
        inside_workspace_home = self.workspace / "codex-home"
        (inside_workspace_home / "sessions").mkdir(parents=True)
        workspace_inside_sessions = self.codex_home / "sessions" / "workspace"
        workspace_inside_sessions.mkdir()
        cases = (
            ("inside-workspace", inside_workspace_home, self.workspace),
            ("contains-workspace", self.codex_home, workspace_inside_sessions),
        )
        for name, codex_home, workspace in cases:
            with self.subTest(name=name):
                summary = self.assert_failure_artifacts(
                    self.run_runtime(
                        "runner",
                        output_name=f"session-boundary-{name}",
                        environment={"CODEX_HOME": str(codex_home)},
                        workspace=workspace,
                    )
                )

                self.assertEqual(summary["actual_route"], [])
                self.assertIn("session root", summary["failure"].lower())
                self.assertFalse((codex_home / "captures").exists())

    def test_rejects_missing_nonregular_or_linked_session_root_before_dispatch(self) -> None:
        missing_home = self.root / "missing-codex-home"
        file_home = self.root / "file-codex-home"
        file_home.mkdir()
        file_home.joinpath("sessions").write_text("not a directory", encoding="utf-8")
        linked_home = self.root / "linked-codex-home"
        linked_home.mkdir()
        linked_target = self.root / "linked-session-target"
        linked_target.mkdir()
        self._directory_link(linked_home / "sessions", linked_target)
        cases = (
            ("missing", missing_home),
            ("file", file_home),
            ("linked", linked_home),
        )
        for name, codex_home in cases:
            with self.subTest(name=name):
                summary = self.assert_failure_artifacts(
                    self.run_runtime(
                        "runner",
                        output_name=f"invalid-session-{name}",
                        environment={"CODEX_HOME": str(codex_home)},
                    )
                )

                self.assertEqual(summary["actual_route"], [])
                self.assertIn("session root", summary["failure"].lower())
                self.assertFalse((codex_home / "captures").exists())

    def test_resolves_external_codex_not_workspace_current_directory_hijack(self) -> None:
        local_codex = self.workspace / ("codex.exe" if os.name == "nt" else "codex")
        shutil.copy2(self.bin_directory / local_codex.name, local_codex)
        local_marker = self.root / "workspace-codex-invoked.txt"
        summary = self.assert_success_summary(
            self.run_runtime(
                "runner",
                output_name="trusted-external-codex",
                controller_cwd=self.workspace,
                environment={
                    "PLUGIN_RUNTIME_LOCAL_CODEX": str(local_codex),
                    "PLUGIN_RUNTIME_LOCAL_MARKER": str(local_marker),
                },
            )
        )

        self.assertEqual(summary["actual_route"], ["runner"])
        captures = self.captured_invocations()
        self.assertTrue(captures)
        self.assertEqual(
            Path(captures[0]["interceptor_executable"]).resolve(),
            (self.bin_directory / local_codex.name).resolve(),
        )
        self.assertFalse(local_marker.exists())

    def test_rejects_workspace_current_directory_codex_when_no_external_trusted_executable_exists(self) -> None:
        local_codex = self.workspace / ("codex.exe" if os.name == "nt" else "codex")
        shutil.copy2(self.bin_directory / local_codex.name, local_codex)
        local_marker = self.root / "workspace-codex-invoked.txt"
        summary = self.assert_failure_artifacts(
            self.run_runtime(
                "runner",
                output_name="no-trusted-external-codex",
                controller_cwd=self.workspace,
                environment={
                    "PATH": str(self.workspace),
                    "PLUGIN_RUNTIME_LOCAL_CODEX": str(local_codex),
                    "PLUGIN_RUNTIME_LOCAL_MARKER": str(local_marker),
                },
            )
        )

        self.assertEqual(summary["actual_route"], [])
        self.assertIn("trusted codex", summary["failure"].lower())
        self.assertFalse(local_marker.exists())
        self.assertFalse(self.captured_invocations())

    def test_rejects_codex_in_controller_current_directory_descendant(self) -> None:
        local_directory = self.non_repository_cwd / "tools"
        local_directory.mkdir()
        local_codex = local_directory / ("codex.exe" if os.name == "nt" else "codex")
        shutil.copy2(self.bin_directory / local_codex.name, local_codex)
        local_marker = self.root / "controller-descendant-codex-invoked.txt"
        summary = self.assert_success_summary(
            self.run_runtime(
                "runner",
                output_name="trusted-external-after-controller-descendant",
                environment={
                    "PATH": os.pathsep.join((str(local_directory), str(self.bin_directory))),
                    "PLUGIN_RUNTIME_LOCAL_CODEX": str(local_codex),
                    "PLUGIN_RUNTIME_LOCAL_MARKER": str(local_marker),
                },
            )
        )

        self.assertEqual(summary["actual_route"], ["runner"])
        captures = self.captured_invocations()
        self.assertTrue(captures)
        self.assertEqual(
            Path(captures[0]["interceptor_executable"]).resolve(),
            (self.bin_directory / local_codex.name).resolve(),
        )
        self.assertFalse(local_marker.exists())

    def test_rejects_codex_physically_inside_real_junction_controller_cwd(self) -> None:
        controller_target = self.root / "junction-controller-target"
        controller_target.mkdir()
        controller_cwd = self.root / "junction-controller-cwd"
        self._windows_junction_or_skip(controller_cwd, controller_target)
        local_directory = controller_target / "tools"
        local_directory.mkdir()
        local_codex = local_directory / "codex.exe"
        shutil.copy2(self.bin_directory / "codex.exe", local_codex)
        local_marker = self.root / "junction-controller-codex-invoked.txt"

        summary = self.assert_success_summary(
            self.run_runtime(
                "runner",
                output_name="trusted-external-after-junction-controller-descendant",
                controller_cwd=controller_cwd,
                environment={
                    "PATH": os.pathsep.join((str(local_directory), str(self.bin_directory))),
                    "PLUGIN_RUNTIME_LOCAL_CODEX": str(local_codex),
                    "PLUGIN_RUNTIME_LOCAL_MARKER": str(local_marker),
                },
            )
        )

        self.assertEqual(summary["actual_route"], ["runner"])
        captures = self.captured_invocations()
        self.assertTrue(captures)
        self.assertEqual(
            Path(captures[0]["interceptor_executable"]).resolve(),
            (self.bin_directory / "codex.exe").resolve(),
        )
        self.assertFalse(local_marker.exists())

    def test_fails_closed_when_controller_cwd_physical_validation_fails(self) -> None:
        source = f"""
import json
import os
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _runtime_paths as runtime_paths
original = runtime_paths._physical_existing_path
def fail_controller_cwd(path, label):
    if label == "Controller current directory":
        raise runtime_paths.RuntimeContractError("fixture cannot resolve controller cwd")
    return original(path, label)
runtime_paths._physical_existing_path = fail_controller_cwd
os.environ["PATH"] = {str(self.bin_directory)!r}
try:
    runtime_paths.trusted_codex_executable(Path({str(self.workspace)!r}))
except runtime_paths.RuntimeContractError as error:
    print(json.dumps({{"rejected": True, "reason": str(error)}}))
else:
    print(json.dumps({{"rejected": False}}))
"""

        process = self.run_runtime_module(source)

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        self.assertTrue(result["rejected"])
        self.assertIn("controller cwd", result["reason"].lower())

    def test_rejects_unsafe_role_config_forms_before_dispatch(self) -> None:
        invalid_configs = {
            "matching-sandbox": '[roles.runner]\nsandbox = "read-only"\n',
            "unknown-role": '[roles.unknown]\nmodel = "gpt-5.6-luna"\n',
            "blank-model": '[roles.runner]\nmodel = ""\n',
            "nonstring-effort": "[roles.runner]\nreasoning_effort = 1\n",
            "malformed": "[roles.runner\nmodel = \\\"gpt-5.6-luna\\\"\n",
        }
        for name, text in invalid_configs.items():
            with self.subTest(name=name):
                config = self.workspace / f"{name}.toml"
                config.write_text(text, encoding="utf-8")
                summary = self.assert_failure_artifacts(
                    self.run_runtime("runner", output_name=f"config-{name}", role_config=config)
                )

                self.assertIn("role-config", summary["failure"].lower())
                self.assertFalse(self.captured_invocations())
        summary = self.assert_failure_artifacts(
            self.run_runtime("runner", output_name="config-directory", role_config=self.workspace)
        )
        self.assertIn("role-config", summary["failure"].lower())
        self.assertFalse(self.captured_invocations())

    def test_model_and_effort_customization_preserves_fixed_sandbox_policy(self) -> None:
        config = self.workspace / "custom-role.toml"
        config.write_text(
            '[roles.runner]\nmodel = "custom-model"\nreasoning_effort = "custom-effort"\n',
            encoding="utf-8",
        )
        summary = self.assert_success_summary(
            self.run_runtime("runner", output_name="custom-role", role_config=config)
        )
        capture = self.captured_invocations()[0]
        dispatch = json.loads(Path(summary["dispatches"]).read_text(encoding="utf-8"))

        self.assertEqual((capture["model"], capture["reasoning_effort"], capture["sandbox"]), ("custom-model", "custom-effort", "read-only"))
        self.assertEqual((dispatch["model"], dispatch["reasoning_effort"], dispatch["sandbox"]), ("custom-model", "custom-effort", "read-only"))

    def test_rejects_actual_linked_role_config_and_artifact_path_before_dispatch(self) -> None:
        target = self.workspace / "target.toml"
        target.write_text('[roles.runner]\nmodel = "custom-model"\n', encoding="utf-8")
        linked_config_parent = self.root / "linked-config-parent"
        linked_config = linked_config_parent / "target.toml"
        linked_output = self.root / "linked-output"
        self._directory_link(linked_config_parent, self.workspace)
        self._directory_link(linked_output, self.artifact_parent)
        config_summary = self.assert_failure_artifacts(
            self.run_runtime("runner", output_name="linked-config", role_config=linked_config)
        )
        output_summary = self.assert_failure_artifacts(
            self.run_runtime(
                "runner",
                output_name="linked-output",
                output_directory=linked_output,
            )
        )

        self.assertIn("role-config", config_summary["failure"].lower())
        self.assertIn("link or reparse", output_summary["failure"].lower())
        self.assertFalse(Path(output_summary["output_directory"]).is_relative_to(self.workspace))
        self.assertFalse(self.captured_invocations())

    def test_rejects_missing_fresh_rollout_when_only_stale_or_unrelated_evidence_exists(self) -> None:
        thread_id = "00000000-0000-0000-0000-000000000123"
        self.write_stale_rollout(thread_id, "runner")
        summary = self.assert_failed_summary(
            self.run_runtime(
                "runner",
                output_name="stale-rollout",
                environment={
                    "PLUGIN_STUB_THREAD_ID": thread_id,
                    "PLUGIN_STUB_MISSING_ROLLOUT": "1",
                    "PLUGIN_STUB_UNRELATED_ROLLOUT": "1",
                },
            )
        )

        self.assertIn("rollout", summary["failure"].lower())

    def test_rejects_invalid_event_json_and_absent_or_mismatched_thread_started(self) -> None:
        failures = (
            ("invalid-json", {"PLUGIN_STUB_INVALID_EVENT_JSON": "1"}, "json"),
            ("missing-thread", {"PLUGIN_STUB_OMIT_THREAD_STARTED": "1"}, "thread"),
            ("wrong-thread", {"PLUGIN_STUB_EVENT_THREAD_ID": "wrong-thread-id"}, "thread"),
        )
        for name, environment, expected in failures:
            with self.subTest(name=name):
                summary = self.assert_failed_summary(
                    self.run_runtime("runner", output_name=name, environment=environment)
                )

                self.assertIn(expected, summary["failure"].lower())

    def test_rejects_ambiguous_or_nonterminal_event_stream_evidence(self) -> None:
        failures = (
            ("duplicate-start", {"PLUGIN_STUB_DUPLICATE_THREAD_STARTED": "1"}, "exactly one"),
            ("missing-terminal", {"PLUGIN_STUB_OMIT_TURN_COMPLETED": "1"}, "turn.completed"),
            ("duplicate-terminal", {"PLUGIN_STUB_DUPLICATE_TURN_COMPLETED": "1"}, "exactly one"),
            ("nonterminal", {"PLUGIN_STUB_EVENT_AFTER_TURN_COMPLETED": "1"}, "final"),
            ("terminal-mismatch", {"PLUGIN_STUB_COMPLETED_THREAD_ID": "wrong-thread"}, "thread"),
            ("terminal-missing-id", {"PLUGIN_STUB_OMIT_COMPLETED_THREAD_ID": "1"}, "thread"),
        )
        for name, environment, expected in failures:
            with self.subTest(name=name):
                summary = self.assert_failed_summary(
                    self.run_runtime("runner", output_name=f"event-{name}", environment=environment)
                )

                self.assertIn(expected, summary["failure"].lower())

    def test_rejects_malformed_persisted_rollout_jsonl(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "runner",
                output_name="malformed-rollout",
                environment={"PLUGIN_STUB_MALFORMED_ROLLOUT": "1"},
            )
        )

        self.assertIn("rollout", summary["failure"].lower())

    def test_rejects_ambiguous_and_out_of_order_persisted_rollout_records(self) -> None:
        failures = (
            ("duplicate-meta", {"PLUGIN_STUB_DUPLICATE_SESSION_META": "1"}, "metadata"),
            ("duplicate-context", {"PLUGIN_STUB_DUPLICATE_CONTEXT": "1"}, "context"),
            ("duplicate-completion", {"PLUGIN_STUB_DUPLICATE_COMPLETION": "1"}, "completion"),
            ("out-of-order", {"PLUGIN_STUB_OUT_OF_ORDER_TIMESTAMP": "1"}, "timestamp"),
        )
        for name, environment, expected in failures:
            with self.subTest(name=name):
                summary = self.assert_failed_summary(
                    self.run_runtime("runner", output_name=f"rollout-{name}", environment=environment)
                )

                self.assertIn(expected, summary["failure"].lower())

    def test_rejects_bounded_reader_limit_and_encoding_violations(self) -> None:
        failures = (
            ("invalid-utf8", {"PLUGIN_STUB_INVALID_UTF8_ROLLOUT": "1"}),
            ("oversized-line", {"PLUGIN_STUB_OVERSIZED_LINE": "1"}),
            ("oversized-total", {"PLUGIN_STUB_OVERSIZED_TOTAL": "1"}),
            ("excessive-records", {"PLUGIN_STUB_EXCESSIVE_RECORDS": "1"}),
        )
        for name, environment in failures:
            with self.subTest(name=name):
                summary = self.assert_failed_summary(
                    self.run_runtime("runner", output_name=f"bounded-{name}", environment=environment)
                )

                self.assertIn("rollout", summary["failure"].lower())

    def test_rejects_same_bytes_rollout_replaced_between_path_check_and_read(self) -> None:
        rollout = self.codex_home / "sessions" / "2026" / "07" / "13" / "replacement.jsonl"
        rollout.parent.mkdir(parents=True)
        payload = (
            b'{"timestamp":"2026-07-13T00:00:00Z","type":"session_meta","payload":{"id":"thread","session_id":"thread","timestamp":"2026-07-13T00:00:00Z","cwd":"workspace","is_ephemeral":false}}\n'
            b'{"timestamp":"2026-07-13T00:00:01Z","type":"turn_context","payload":{"model":"model","effort":"low","sandbox_policy":{"type":"read-only"}}}\n'
            b'{"timestamp":"2026-07-13T00:00:02Z","type":"event_msg","payload":{"type":"task_complete"}}\n'
        )
        rollout.write_bytes(payload)
        source = f"""
import json
import os
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _runtime_evidence as evidence
from _runtime_paths import RuntimeContractError
rollout = Path({str(rollout)!r})
session_root = Path({str(self.codex_home / 'sessions')!r})
replacement = rollout.with_suffix('.replacement')
original_open = evidence.os.open
open_count = 0
def replace_then_open(path, flags, *arguments):
    global open_count
    if Path(path) == rollout:
        open_count += 1
    if open_count == 2:
        replacement.write_bytes(rollout.read_bytes())
        replacement.replace(rollout)
    return original_open(path, flags, *arguments)
evidence.os.open = replace_then_open
try:
    evidence.read_rollout_records(rollout, session_root)
except RuntimeContractError as error:
    print(json.dumps({{"rejected": True, "reason": str(error)}}))
else:
    print(json.dumps({{"rejected": False}}))
"""
        process = self.run_runtime_module(source)

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        self.assertTrue(result["rejected"])
        self.assertIn("identity", result["reason"].lower())

    def test_rejects_same_inode_rollout_rewritten_between_prehash_and_locked_read(self) -> None:
        rollout = self.codex_home / "sessions" / "2026" / "07" / "13" / "in-place-rewrite.jsonl"
        rollout.parent.mkdir(parents=True)
        before_payload = (
            b'{"timestamp":"2026-07-13T00:00:00Z","type":"session_meta","payload":{"id":"thread","session_id":"thread","timestamp":"2026-07-13T00:00:00Z","cwd":"workspace","is_ephemeral":false}}\n'
            b'{"timestamp":"2026-07-13T00:00:01Z","type":"turn_context","payload":{"model":"model-before","effort":"low","sandbox_policy":{"type":"read-only"}}}\n'
            b'{"timestamp":"2026-07-13T00:00:02Z","type":"event_msg","payload":{"type":"task_complete"}}\n'
        )
        after_payload = before_payload.replace(b"model-before", b"model-after!")
        self.assertEqual(len(before_payload), len(after_payload))
        rollout.write_bytes(before_payload)
        source = f"""
import json
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _runtime_rollout_reader as reader
from _runtime_paths import RuntimeContractError
rollout = Path({str(rollout)!r})
session_root = Path({str(self.codex_home / 'sessions')!r})
after_payload = {after_payload!r}
original_open = reader.os.open
open_count = 0
def rewrite_after_prehash(path, flags, *arguments):
    global open_count
    if Path(path) == rollout:
        open_count += 1
        if open_count == 2:
            with rollout.open("r+b") as stream:
                stream.write(after_payload)
                stream.truncate()
    return original_open(path, flags, *arguments)
reader.os.open = rewrite_after_prehash
try:
    reader.read_rollout_records(rollout, session_root)
except RuntimeContractError as error:
    print(json.dumps({{"rejected": True, "reason": str(error)}}))
else:
    print(json.dumps({{"rejected": False}}))
"""
        process = self.run_runtime_module(source)

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        self.assertTrue(result["rejected"])
        self.assertIn("content", result["reason"].lower())

    def test_rejects_missing_final_response_before_reporting_route_success(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "runner",
                output_name="missing-final",
                environment={"PLUGIN_STUB_OMIT_FINAL": "1"},
            )
        )

        self.assertEqual(summary["actual_route"], ["runner"])
        self.assertIn("final", summary["failure"].lower())

    def test_rejects_blank_final_response_before_reporting_route_success(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "runner",
                output_name="blank-final",
                environment={"PLUGIN_STUB_BLANK_FINAL": "1"},
            )
        )

        self.assertEqual(summary["actual_route"], ["runner"])
        self.assertIn("final", summary["failure"].lower())

    def test_rejects_nonzero_child_exit_before_reporting_route_success(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "runner",
                output_name="nonzero-child",
                environment={"PLUGIN_STUB_EXIT_CODE": "9"},
            )
        )

        self.assertEqual(summary["actual_route"], ["runner"])
        self.assertIn("exited", summary["failure"].lower())

    def test_rejects_nonsequential_dispatch_timeline(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "worker,reviewer",
                output_name="timeline-reversed",
                environment={"PLUGIN_STUB_TIMELINE_REVERSED": "1"},
            )
        )

        self.assertEqual(summary["actual_route"], ["worker", "reviewer"])
        self.assertIn("timestamp", summary["failure"].lower())

    def test_rejects_each_persisted_model_effort_and_sandbox_mismatch(self) -> None:
        mismatches = (
            ("model", {"PLUGIN_STUB_MODEL_OVERRIDE": "wrong-model"}),
            ("effort", {"PLUGIN_STUB_EFFORT_OVERRIDE": "wrong-effort"}),
            ("sandbox", {"PLUGIN_STUB_SANDBOX_OVERRIDE": "wrong-sandbox"}),
        )
        for name, environment in mismatches:
            with self.subTest(name=name):
                summary = self.assert_failed_summary(
                    self.run_runtime("runner", output_name=f"tuple-{name}", environment=environment)
                )

                self.assertIn("tuple", summary["failure"].lower())

    def test_rejects_malformed_reviewer_output_with_a_schema_dispatched_reviewer(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "worker,reviewer",
                output_name="malformed-reviewer",
                environment={"PLUGIN_STUB_REVIEWER_MALFORMED": "1"},
            )
        )
        captures = self.captured_invocations()

        self.assertEqual(summary["actual_route"], ["worker", "reviewer"])
        self.assertEqual(summary["recovery_count"], 0)
        self.assertIn("reviewer", summary["failure"].lower())
        self.assertTrue(captures[-1]["output_schema"])

    def test_second_reviewer_rejection_reaches_four_dispatches_with_schema_payloads(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "worker,reviewer",
                output_name="second-rejection",
                environment={"PLUGIN_STUB_REVIEWER_VERDICTS": "changes_required,changes_required"},
            )
        )
        captures = self.captured_invocations()

        self.assertEqual(summary["actual_route"], ["worker", "reviewer", "worker", "reviewer"])
        self.assertEqual(summary["recovery_count"], 1)
        self.assertIn("second", summary["failure"].lower())
        self.assertEqual(len(captures), 4)
        self.assertTrue(captures[1]["output_schema"])
        self.assertTrue(captures[3]["output_schema"])

    def test_reviewer_changes_required_then_approved_succeeds_after_one_correction(self) -> None:
        summary = self.assert_success_summary(
            self.run_runtime(
                "worker,reviewer",
                output_name="review-recovery-success",
                environment={"PLUGIN_STUB_REVIEWER_VERDICTS": "changes_required,approved"},
            )
        )

        self.assertEqual(summary["actual_route"], ["worker", "reviewer", "worker", "reviewer"])
        self.assertEqual(summary["recovery_count"], 1)
        self.assertEqual(len(self.captured_invocations()), 4)
