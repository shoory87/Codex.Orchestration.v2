from __future__ import annotations

import json
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from tests.wrapper_test_support import ROOT, WrapperTestCase
from tests.plugin_legacy_test_support import RecordingInvoker, role_catalog


SCRIPTS = (
    ROOT
    / "plugins"
    / "codex-orchestration"
    / "skills"
    / "codex-orchestrator"
    / "scripts"
)
PYTHON_ENTRYPOINT = SCRIPTS / "run_orchestration.py"
STUB = ROOT / "tests" / "fixtures" / "codex_stub.py"
ROUTES = ("runner", "worker,reviewer", "deep-reasoner,worker,reviewer")
COMPATIBILITY_FIXTURE = ROOT / "tests" / "fixtures" / "v0_2_compatibility.json"


def load_python_entrypoint() -> ModuleType:
    spec = importlib.util.spec_from_file_location("todo5_python_baseline", PYTHON_ENTRYPOINT)
    if spec is None or spec.loader is None:
        raise AssertionError("legacy Python entrypoint could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class LegacyBaselineCharacterizationTests(WrapperTestCase):
    def test_current_python_entry_runs_all_three_routes_unchanged(self) -> None:
        # Given: the current Python entrypoint and executable Codex stub.
        module = load_python_entrypoint()
        original_run = subprocess.run
        environment = os.environ.copy()
        environment["CODEX_HOME"] = str(self.codex_home)

        def run_stub(command: tuple[str, ...], **keywords: str | bool) -> subprocess.CompletedProcess[str]:
            completed = original_run(
                (sys.executable, str(STUB), *command[1:]),
                input=keywords["input"],
                text=True,
                capture_output=True,
                check=False,
                env=environment,
            )
            if completed.returncode != 0:
                raise AssertionError(completed.stderr)
            return completed

        for route in ROUTES:
            with self.subTest(route=route):
                output = self.root / "work" / f"python-baseline-{route.replace(',', '-')}"

                # When: the unchanged entrypoint runs a supported legacy route.
                stdout = io.StringIO()
                argv = [
                        str(PYTHON_ENTRYPOINT),
                        "--workspace",
                        str(self.root),
                        "--route",
                        route,
                        "--task",
                        "Baseline task bytes: ; $(not-a-shell)",
                        "--output-directory",
                        str(output),
                ]
                with (
                    patch.object(sys, "argv", argv),
                    patch.object(module.subprocess, "run", side_effect=run_stub),
                    redirect_stdout(stdout),
                ):
                    exit_code = module.main()

                # Then: normalized dispatch order and stdout shape remain stable.
                payload = json.loads(stdout.getvalue())
                self.assertEqual(exit_code, 0, payload)
                self.assertEqual(set(payload), {"dispatches"})
                self.assertEqual(
                    [item["role"] for item in payload["dispatches"]],
                    route.split(","),
                )

    def test_current_powershell_wrapper_runs_all_three_routes_unchanged(self) -> None:
        for route in ROUTES:
            with self.subTest(route=route):
                # Given: a current wrapper fixture with workspace role contracts.
                output = self.root / "work" / f"powershell-baseline-{route.replace(',', '-')}"

                # When: the unchanged wrapper runs a supported legacy route.
                process = self.run_route(tuple(route.split(",")), output_directory=output)

                # Then: summary, dispatch order, and process-zero semantics remain stable.
                summary = json.loads(process.stdout)
                dispatches = [
                    json.loads(line)
                    for line in Path(summary["dispatches"]).read_text(encoding="utf-8").splitlines()
                ]
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertTrue(summary["success"])
                self.assertEqual(summary["base_route"], route.split(","))
                self.assertEqual(
                    [item["requested_role"] for item in dispatches],
                    route.split(","),
                )


class LegacyEngineTests(unittest.TestCase):
    def test_legacy_contract_matches_normative_compatibility_fixture(self) -> None:
        # Given/When: the normative compatibility fixture is parsed.
        fixture = json.loads(COMPATIBILITY_FIXTURE.read_text(encoding="utf-8"))
        profiles = fixture["profiles"]

        # Then: both profiles retain their distinct config, context, and failure contracts.
        self.assertEqual(profiles["python-legacy"]["stdout_shape"], ["dispatches"])
        self.assertEqual(profiles["python-legacy"]["child_failure_exit"], 1)
        self.assertEqual(profiles["powershell-legacy"]["max_recovery_cycles"], 1)
        self.assertEqual(profiles["powershell-legacy"]["route_failure_process_exit"], 0)

    def test_engine_exposes_two_distinct_typed_profiles(self) -> None:
        # Given: the packaged script directory on the import path.
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))

        # When: the new legacy engine API is imported.
        from orchestration_legacy import LegacyProfile

        # Then: the two public compatibility profiles remain distinct.
        self.assertEqual(
            tuple(profile.value for profile in LegacyProfile),
            ("python-legacy", "powershell-legacy"),
        )

    def test_python_profile_runs_exact_routes_with_same_original_task(self) -> None:
        from orchestration_legacy import LegacyRequest, run_python_legacy
        from orchestration_session_types import CodexExecutable

        for route in ROUTES:
            with self.subTest(route=route), tempfile.TemporaryDirectory() as raw_root:
                # Given: a frozen role catalog and one exact legacy route.
                root = Path(raw_root) / route.replace(",", "-")
                invoker = RecordingInvoker()
                request = LegacyRequest(
                    workspace=ROOT,
                    output_directory=root,
                    route=route,
                    task="Same original task ; $(stdin-only)",
                    codex_executable=CodexExecutable(command="codex", prefix=()),
                )

                # When: the Python compatibility profile dispatches it.
                result = run_python_legacy(request, role_catalog(), invoker)

                # Then: order, directory names, prompt inputs, and payload are legacy-stable.
                self.assertEqual([item.role for item in result.dispatches], route.split(","))
                self.assertEqual(result.exit_code, 0)
                self.assertEqual(set(result.to_payload()), {"dispatches"})
                self.assertTrue(all(item.task == request.task for item in invoker.requests))
                self.assertEqual(
                    [Path(item.output_directory).name for item in invoker.requests],
                    [f"dispatch-{index:02d}-{role}" for index, role in enumerate(route.split(","), 1)],
                )

    def test_python_profile_stops_on_first_child_failure(self) -> None:
        from orchestration_legacy import LegacyRequest, run_python_legacy
        from orchestration_session_types import CodexExecutable

        # Given: a three-role route whose second child fails.
        invoker = RecordingInvoker(fail_at=2)
        with tempfile.TemporaryDirectory() as raw_root:
            request = LegacyRequest(
                workspace=ROOT,
                output_directory=Path(raw_root),
                route="deep-reasoner,worker,reviewer",
                task="Stop after the failing worker.",
                codex_executable=CodexExecutable(command="codex", prefix=()),
            )

            # When: the Python profile runs the route.
            result = run_python_legacy(request, role_catalog(), invoker)

        # Then: reviewer is not dispatched and legacy exit intent is one.
        self.assertEqual([item.role for item in result.dispatches], ["deep-reasoner", "worker"])
        self.assertEqual(result.exit_code, 1)

    def test_powershell_profile_aggregates_routes_and_selects_last_worker(self) -> None:
        from orchestration_legacy import LegacyRequest, run_powershell_legacy
        from orchestration_session_types import CodexExecutable

        for route in ROUTES:
            with self.subTest(route=route), tempfile.TemporaryDirectory() as raw_root:
                # Given: one exact route and a snapshotted workspace contract catalog.
                output = Path(raw_root) / "output"
                invoker = RecordingInvoker()
                request = LegacyRequest(
                    workspace=ROOT,
                    output_directory=output,
                    route=route,
                    task="PowerShell-compatible task",
                    codex_executable=CodexExecutable(command="codex", prefix=()),
                )

                # When: the PowerShell compatibility engine runs the route.
                result = run_powershell_legacy(request, role_catalog(), ROOT / "schemas" / "reviewer-output.schema.json", invoker)

                # Then: route data stays process-zero and aggregate artifacts are complete.
                summary = result.to_summary()
                self.assertTrue(result.success)
                self.assertEqual(result.process_exit_code, 0)
                self.assertEqual(summary["actual_route"], route.split(","))
                self.assertEqual(
                    set(summary),
                    {"success", "base_route", "actual_route", "recovery_count", "failure", "workspace", "output_directory", "events", "diagnostics", "final", "dispatches", "route_summary"},
                )
                self.assertEqual(json.loads(Path(summary["route_summary"]).read_text(encoding="utf-8")), summary)
                expected_final = "RUNNER_RESULT_1" if route == "runner" else next(
                    Path(item.evidence.final).read_text(encoding="utf-8").strip()
                    for item in reversed(invoker.requests_results)
                    if item.role.name.value != "reviewer"
                )
                self.assertEqual(Path(summary["final"]).read_text(encoding="utf-8"), expected_final)

    def test_powershell_profile_bounds_labeled_context_and_recovers_once(self) -> None:
        from orchestration_legacy import LegacyRequest, run_powershell_legacy
        from orchestration_session_types import CodexExecutable

        # Given: an initial rejection followed by approval and oversized role results.
        invoker = RecordingInvoker(reviewer_verdicts=["changes_required", "approved"], result_padding=13000)
        with tempfile.TemporaryDirectory() as raw_root:
            request = LegacyRequest(
                workspace=ROOT,
                output_directory=Path(raw_root),
                route="worker,reviewer",
                task="Repair safely.",
                codex_executable=CodexExecutable(command="codex", prefix=()),
            )

            # When: the reviewer requests one correction.
            result = run_powershell_legacy(request, role_catalog(), ROOT / "schemas" / "reviewer-output.schema.json", invoker)

            # Then: exactly one worker/reviewer pair is appended with bounded provenance labels.
            self.assertTrue(result.success)
            self.assertEqual(result.actual_route, ("worker", "reviewer", "worker", "reviewer"))
            self.assertEqual(result.recovery_count, 1)
            self.assertTrue(all(len(item.context) <= 12000 for item in invoker.requests))
            self.assertIn("Completed worker result:\n", invoker.requests[1].context)
            self.assertIn("Original task:\nRepair safely.", invoker.requests[2].task)
            self.assertIn("finding-2", invoker.requests[2].task)

    def test_powershell_profile_fails_closed_but_keeps_process_zero(self) -> None:
        from orchestration_legacy import LegacyRequest, run_powershell_legacy
        from orchestration_session_types import CodexExecutable

        cases = (
            RecordingInvoker(invalid_reviewer=True),
            RecordingInvoker(reviewer_verdicts=["changes_required", "changes_required"]),
            RecordingInvoker(fail_at=1),
        )
        for invoker in cases:
            with self.subTest(invoker=invoker), tempfile.TemporaryDirectory() as raw_root:
                # Given/When: a route-level legacy failure occurs.
                result = run_powershell_legacy(
                    LegacyRequest(ROOT, Path(raw_root), "worker,reviewer", "Task", CodexExecutable("codex", ())),
                    role_catalog(),
                    ROOT / "schemas" / "reviewer-output.schema.json",
                    invoker,
                )

                # Then: failure remains summary data with a blank aggregate final.
                self.assertFalse(result.success)
                self.assertEqual(result.process_exit_code, 0)
                self.assertEqual(Path(result.final).read_text(encoding="utf-8"), "")

    def test_powershell_contract_loader_snapshots_all_roles_before_dispatch(self) -> None:
        from orchestration_legacy import load_powershell_role_catalog

        # Given: all four workspace-native role contracts and a route using only runner.
        with tempfile.TemporaryDirectory() as raw_root:
            workspace = Path(raw_root)
            shutil.copytree(ROOT / ".codex" / "agents", workspace / ".codex" / "agents")
            catalog = load_powershell_role_catalog(workspace)
            original_model = catalog.runner.model

            # When: every contract is mutated after the loader returns.
            for contract in workspace.joinpath(".codex", "agents").glob("*.toml"):
                contract.write_text('model = "mutated"\n', encoding="utf-8")

            # Then: the frozen catalog still contains every original snapshot.
            self.assertEqual(len(tuple(catalog)), 4)
            self.assertEqual(catalog.runner.model, original_model)
            self.assertNotEqual(catalog.runner.model, "mutated")

    def test_python_profile_rejects_nonexact_route_spellings(self) -> None:
        from orchestration_legacy import LegacyRouteError, parse_legacy_route

        for route in ("Runner", "worker,Reviewer", "worker, reviewer", "reviewer,worker", ""):
            with self.subTest(route=route):
                # Given/When/Then: any nonexact route fails at the shared typed boundary.
                with self.assertRaises(LegacyRouteError):
                    parse_legacy_route(route)


if __name__ == "__main__":
    unittest.main()
