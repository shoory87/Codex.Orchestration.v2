from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from tests.wrapper_test_support import ROOT, WrapperTestCase


PYTHON_ENTRYPOINT = (
    ROOT
    / "plugins"
    / "codex-orchestration"
    / "skills"
    / "codex-orchestrator"
    / "scripts"
    / "run_orchestration.py"
)
FIXTURE = ROOT / "tests" / "fixtures" / "v0_2_compatibility.json"
DESIGN = ROOT / "docs" / "v0.2-design.md"

ENTRYPOINT_ROUTE_MATRIX = {
    "python": {
        "runner": "python-legacy",
        "worker,reviewer": "python-legacy",
        "deep-reasoner,worker,reviewer": "python-legacy",
        "orchestrated": "orchestrated-v1",
    },
    "powershell": {
        "runner": "powershell-legacy",
        "worker,reviewer": "powershell-legacy",
        "deep-reasoner,worker,reviewer": "powershell-legacy",
        "orchestrated": "orchestrated-v1",
    },
}
EXIT_CODES = {
    "success": 0,
    "usage_or_config": 2,
    "child_or_session_evidence_failure": 10,
    "payload_schema_or_provenance_failure": 11,
    "path_or_safety_violation": 12,
    "recovery_exhausted_or_final_blocked": 13,
    "internal_controller_failure": 70,
    "user_cancellation": 130,
}
STAGE_INPUT_MATRIX = {
    "initial_plan": ["original_task", "research_scope"],
    "research": ["initial_plan.runner_brief"],
    "implementation_plan": ["initial_plan", "runner_research"],
    "worker_attempt_1": ["implementation_plan.worker_brief"],
    "reviewer_attempt_1": ["implementation_plan.review_brief", "worker_attempt_1"],
    "worker_attempt_2": [
        "implementation_plan.worker_brief",
        "reviewer_attempt_1.required_fixes",
    ],
    "reviewer_attempt_2": ["implementation_plan.review_brief", "worker_attempt_2"],
    "final_report": ["implementation_plan", "latest_worker", "latest_reviewer"],
}


def load_python_entrypoint() -> ModuleType:
    spec = importlib.util.spec_from_file_location("v0_2_legacy_entrypoint", PYTHON_ENTRYPOINT)
    if spec is None or spec.loader is None:
        raise RuntimeError("Python orchestration entrypoint could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PythonLegacyCharacterizationTests(unittest.TestCase):
    def test_route_table_and_bundled_config_are_stable(self) -> None:
        module = load_python_entrypoint()

        self.assertEqual(
            module.ROUTES,
            {
                "runner": ("runner",),
                "worker,reviewer": ("worker", "reviewer"),
                "deep-reasoner,worker,reviewer": (
                    "deep-reasoner",
                    "worker",
                    "reviewer",
                ),
            },
        )
        roles = module.load_roles(ROOT, None)
        self.assertEqual(
            {
                name: (role.model, role.reasoning_effort, role.sandbox)
                for name, role in roles.items()
            },
            {
                "deep-reasoner": ("gpt-5.6-sol", "xhigh", "read-only"),
                "worker": ("gpt-5.6-terra", "medium", "workspace-write"),
                "runner": ("gpt-5.6-luna", "low", "read-only"),
                "reviewer": ("gpt-5.6-terra", "high", "read-only"),
            },
        )

    def test_explicit_config_precedes_workspace_config(self) -> None:
        module = load_python_entrypoint()

        with tempfile.TemporaryDirectory() as raw_directory:
            workspace = Path(raw_directory)
            workspace.joinpath(".codex-orchestration.toml").write_text(
                '[roles.runner]\nreasoning_effort = "medium"\n',
                encoding="utf-8",
            )
            explicit = workspace / "explicit.toml"
            explicit.write_text(
                '[roles.runner]\nreasoning_effort = "high"\n',
                encoding="utf-8",
            )

            self.assertEqual(module.load_roles(workspace, None)["runner"].reasoning_effort, "medium")
            self.assertEqual(
                module.load_roles(workspace, explicit)["runner"].reasoning_effort,
                "high",
            )

    def test_same_task_dispatches_and_child_failure_exit_are_stable(self) -> None:
        module = load_python_entrypoint()
        task = "Keep this exact task for every legacy role."
        completed = (
            subprocess.CompletedProcess(args=("codex",), returncode=0, stdout="{}\n", stderr=""),
            subprocess.CompletedProcess(args=("codex",), returncode=7, stdout="{}\n", stderr="boom"),
        )

        with tempfile.TemporaryDirectory() as raw_directory:
            root = Path(raw_directory)
            output = root / "output"
            argv = [
                str(PYTHON_ENTRYPOINT),
                "--workspace",
                str(root),
                "--route",
                "worker,reviewer",
                "--task",
                task,
                "--output-directory",
                str(output),
            ]
            stdout = io.StringIO()
            with (
                patch.object(sys, "argv", argv),
                patch.object(module.subprocess, "run", side_effect=completed) as run,
                redirect_stdout(stdout),
            ):
                exit_code = module.main()

        parsed = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 1)
        self.assertEqual(set(parsed), {"dispatches"})
        self.assertEqual([item["role"] for item in parsed["dispatches"]], ["worker", "reviewer"])
        self.assertEqual([item["exit_code"] for item in parsed["dispatches"]], [0, 7])
        self.assertEqual(run.call_count, 2)
        self.assertTrue(all(f"Original task:\n{task}\n" in call.kwargs["input"] for call in run.call_args_list))


class PowerShellLegacyCharacterizationTests(WrapperTestCase):
    def test_route_summary_and_single_recovery_are_stable(self) -> None:
        output = self.root / "work" / "recovery-characterization"

        process = self.run_route(
            ("worker", "reviewer"),
            output_directory=output,
            environment={"PILOT_STUB_REVIEWER_VERDICTS": "changes_required,changes_required"},
        )

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        summary = json.loads(process.stdout)
        self.assertFalse(summary["success"])
        self.assertEqual(summary["recovery_count"], 1)
        self.assertEqual(summary["actual_route"], ["worker", "reviewer", "worker", "reviewer"])
        self.assertEqual(json.loads(Path(summary["route_summary"]).read_text(encoding="utf-8")), summary)
        self.assertEqual(Path(summary["final"]).read_text(encoding="utf-8"), "")


class V02DesignContractTests(unittest.TestCase):
    def test_fixture_has_every_entrypoint_route_cell_and_exit_code(self) -> None:
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

        self.assertEqual(fixture["entrypoint_route_matrix"], ENTRYPOINT_ROUTE_MATRIX)
        self.assertEqual(fixture["exit_codes"], EXIT_CODES)

    def test_fixture_has_exact_six_and_eight_stage_graphs_and_input_matrix(self) -> None:
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

        self.assertEqual(
            fixture["orchestrated"]["happy_path"]["stages"],
            [
                "initial_plan",
                "research",
                "implementation_plan",
                "worker_attempt_1",
                "reviewer_attempt_1",
                "final_report",
            ],
        )
        self.assertEqual(
            fixture["orchestrated"]["recovery_path"]["stages"],
            [
                "initial_plan",
                "research",
                "implementation_plan",
                "worker_attempt_1",
                "reviewer_attempt_1",
                "worker_attempt_2",
                "reviewer_attempt_2",
                "final_report",
            ],
        )
        self.assertEqual(fixture["stage_input_matrix"], STAGE_INPUT_MATRIX)

    def test_fixture_profiles_and_policies_are_explicit_and_documented(self) -> None:
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        profiles = fixture["profiles"]
        policies = fixture["policies"]

        self.assertEqual(set(profiles), {"python-legacy", "powershell-legacy", "orchestrated-v1"})
        self.assertEqual(profiles["python-legacy"]["config_source"], "packaged-defaults-plus-one-optional-override")
        self.assertEqual(profiles["python-legacy"]["prompt_context"], "same-original-task-for-every-role")
        self.assertEqual(profiles["python-legacy"]["stdout_shape"], ["dispatches"])
        self.assertEqual(profiles["python-legacy"]["child_failure_exit"], 1)
        self.assertEqual(profiles["powershell-legacy"]["config_source"], "workspace-.codex-agents-snapshotted-before-dispatch")
        self.assertEqual(profiles["powershell-legacy"]["prompt_context"], "bounded-labeled-cumulative-upstream-context")
        self.assertEqual(profiles["powershell-legacy"]["route_failure_process_exit"], 0)
        self.assertEqual(profiles["powershell-legacy"]["max_recovery_cycles"], 1)
        self.assertEqual(profiles["orchestrated-v1"]["engine"], "packaged-python")
        self.assertEqual(profiles["orchestrated-v1"]["failure_exit"], "nonzero-per-exit-code-map")
        self.assertIn("controller-owned-structured", profiles["orchestrated-v1"]["artifacts"])
        self.assertEqual(policies["config_precedence"]["orchestrated-v1"], [
            "packaged_defaults",
            "workspace_.codex-orchestration.toml",
            "explicit_--role-config",
        ])
        self.assertEqual(policies["evidence"]["owner"], "controller")
        self.assertEqual(policies["evidence"]["location"], "outside_target_workspace")
        self.assertEqual(policies["evidence"]["content_warning"], "may-contain-sensitive-task-and-model-content")
        self.assertEqual(
            policies["deferred"],
            {
                "allowed_files": "soft_scope_only",
                "native_child_spawning": "not_used",
                "parallel_workers": "not_used",
                "additional_recovery_cycles": "not_used",
                "network_isolation": "research_scope_is_prompt_and_audit_policy_only",
                "automatic_redaction": "not_provided",
                "retention_management": "not_provided",
                "evaluator_mode_orchestrated": "unchanged_evaluation_term_not_public_route",
            },
        )
        design = DESIGN.read_text(encoding="utf-8")
        for required in (
            "python-legacy",
            "powershell-legacy",
            "orchestrated-v1",
            "initial_plan -> research -> implementation_plan",
            "controller-owned",
            "outside the target workspace",
            "soft task scope",
            "evaluation mode",
        ):
            self.assertIn(required, design)


if __name__ == "__main__":
    unittest.main()
