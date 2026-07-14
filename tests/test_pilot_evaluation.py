from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tests.pilot_evaluation_test_support import BOUNDARIES, ROOT, PilotEvaluationTestCase


class PilotEvaluationTests(PilotEvaluationTestCase):
    def test_baseline_uses_external_trusted_executable_when_path_and_cwd_have_a_local_shadow(self) -> None:
        local_bin = self.root / "bin"
        local_bin.mkdir()
        marker = self.root / "untrusted-baseline-codex-ran.txt"
        local_bin.joinpath("codex.cmd").write_text(
            "@echo off\r\n"
            f'echo untrusted>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        self.git("add", "-f", "bin/codex.cmd")
        self.git("commit", "--quiet", "-m", "fixture local codex shadow")
        path = os.pathsep.join((str(local_bin), str(self.bin_dir), os.environ["PATH"]))

        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "1", "-RunId", "trusted-baseline",
            environment={"PATH": path},
            cwd=self.root,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists())

    def test_baseline_uses_external_trusted_executable_when_controller_cwd_has_a_local_shadow(self) -> None:
        controller_cwd = self.root.parent / f"{self.root.name}-pilot-controller-cwd"
        local_bin = controller_cwd / "bin"
        local_bin.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, controller_cwd, ignore_errors=True)
        marker = controller_cwd / "untrusted-baseline-codex-ran.txt"
        local_bin.joinpath("codex.cmd").write_text(
            "@echo off\r\n"
            f'echo untrusted>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        path = os.pathsep.join((str(local_bin), str(self.bin_dir), os.environ["PATH"]))

        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "1", "-RunId", "trusted-baseline-controller-cwd",
            environment={"PATH": path},
            cwd=controller_cwd,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(marker.exists())

    def test_baseline_rejects_duplicate_missing_and_mismatched_terminal_event_evidence(self) -> None:
        cases = (
            ("duplicate", {"PILOT_STUB_DUPLICATE_THREAD_STARTED": "1"}),
            ("missing", {"PILOT_STUB_OMIT_TURN_COMPLETED": "1"}),
            ("duplicate-terminal", {"PILOT_STUB_DUPLICATE_TURN_COMPLETED": "1"}),
            ("nonterminal", {"PILOT_STUB_EVENT_AFTER_TURN_COMPLETED": "1"}),
            ("mismatched", {"PILOT_STUB_COMPLETED_THREAD_ID": "wrong-thread"}),
        )
        for name, environment in cases:
            with self.subTest(name=name):
                run_id = f"event-{name}"
                result = self.run_runner(
                    "-Mode", "baseline", "-Cases", "1", "-RunId", run_id,
                    environment=environment,
                )

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.read_rows(run_id)[0]["event_validation_ok"], "False")

    def test_case_one_contract_tracks_readme_fixture_and_prompt(self) -> None:
        readme = ROOT.joinpath("README.md").read_text(encoding="utf-8")
        pilot_boundaries = readme.split("## Pilot boundaries\n", maxsplit=1)[1]
        expected = tuple(
            line.removeprefix("- ")
            for line in pilot_boundaries.splitlines()
            if line.startswith("- ")
        )

        self.assertEqual(BOUNDARIES, expected)
        prompt = ROOT.joinpath("tests", "pilot-prompts", "01-query.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("the six pilot boundaries", prompt)

    def test_injects_host_python_path_into_python_case_prompts(self) -> None:
        result = self.run_runner("-Mode", "all", "-Cases", "3", "-RunId", "python-path")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for row in self.read_rows("python-path"):
            case_directory = Path(row["final"]).parent
            prompt_path = (
                case_directory / "captured-prompt.txt"
                if row["mode"] == "baseline"
                else case_directory / "dispatch-01-worker" / "captured-prompt.txt"
            )
            prompt = prompt_path.read_text(encoding="utf-8")
            instruction = next(
                line
                for line in prompt.splitlines()
                if line.startswith('Use the literal executable "')
            )
            executable = Path(instruction.split('"')[1])
            self.assertTrue(executable.is_absolute())
            self.assertTrue(executable.is_file())
            self.assertFalse(executable.is_relative_to(self.root))
            probe = subprocess.run(
                (str(executable), "-c", "import sys; print(sys.executable)"),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
            self.assertEqual(Path(probe.stdout.strip()).resolve(), Path(sys.executable).resolve())
            self.assertIn(
                "The evaluator intentionally collects ignored work/case-* artifacts.",
                prompt,
            )

    def test_preprovisions_stale_cache_for_deep_researcher(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "7",
            "-RunId",
            "preprovisioned-cache",
            environment={"PILOT_STUB_CAPTURE_INITIAL_CASE_SEVEN": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        capture = self.result_dir("preprovisioned-cache").joinpath(
            "orchestrated-07-root-cause",
            "dispatch-01-deep-reasoner",
            "captured-initial-case-seven.txt",
        )
        source = capture.read_text(encoding="utf-8")
        self.assertIn("class Cache:", source)
        self.assertNotIn("self._cache.pop", source)
        self.assertFalse(source.startswith("\ufeff"))

    def test_case_seven_prompt_declares_the_preprovisioned_fixture(self) -> None:
        prompt = ROOT.joinpath("tests", "pilot-prompts", "07-root-cause.txt").read_text(
            encoding="utf-8"
        )

        self.assertIn("A stale cache fixture is pre-provisioned", prompt)

    def test_case_one_windows_boundary_is_concise(self) -> None:
        self.assertEqual(
            BOUNDARIES[4],
            "Windows에서는 새 전역 설정을 만들지 않으며, `worker`만 기존 Windows sandbox 설정으로 `workspace-write`를 사용합니다.",
        )

    def test_implementation_prompts_state_static_and_git_constraints(self) -> None:
        case_three = ROOT.joinpath("tests", "pilot-prompts", "03-small-implementation.txt").read_text(
            encoding="utf-8"
        )
        case_seven = ROOT.joinpath("tests", "pilot-prompts", "07-root-cause.txt").read_text(
            encoding="utf-8"
        )

        for prompt in (case_three, case_seven):
            self.assertIn("Do not add an `if __name__` runner block.", prompt)
            self.assertIn("Do not run git add, git commit, or git reset.", prompt)
        self.assertIn('greet("Ada")', case_three)
        self.assertIn('"Hello, Ada!"', case_three)
        self.assertIn('Use "old" then "new" in the unittest.', case_seven)

    def test_full_matrix_prompts_disclose_their_exact_evidence_contracts(self) -> None:
        prompts = {
            number: ROOT.joinpath("tests", "pilot-prompts", f"{number:02d}-{name}.txt").read_text(
                encoding="utf-8"
            )
            for number, name in (
                (2, "log-summary"),
                (4, "test-fix"),
                (5, "multi-file"),
                (6, "refactor"),
                (8, "high-risk-review"),
            )
        }

        self.assertIn('git log --reverse --format="%h %s"', prompts[2])
        self.assertIn('Worktree is clean.', prompts[2])
        self.assertIn("Do not add an `if __name__` runner block.", prompts[4])
        self.assertIn("before the required red run", prompts[4])
        self.assertIn("Every test method must call `total_value`", prompts[5])
        self.assertIn("subtotal_with_tax", prompts[6])
        self.assertIn("subtotal_with_discount", prompts[6])
        self.assertIn("self.assertEqual", prompts[6])
        self.assertIn("[10.0, 5.0]", prompts[6])
        self.assertIn("18.0", prompts[6])
        self.assertIn("12.0", prompts[6])
        self.assertIn("dict[str, int]", prompts[8])
        self.assertIn('raise ValueError("...")', prompts[8])
        self.assertIn("literal expected state tuple", prompts[8])

    def test_reviewer_defers_controller_owned_process_evidence(self) -> None:
        reviewer = ROOT.joinpath(".codex", "agents", "reviewer.toml").read_text(
            encoding="utf-8"
        )

        self.assertIn("The controller validates chronological process evidence.", reviewer)
        self.assertIn("Do not require a durable pre-change snapshot or transcript.", reviewer)

    def test_all_cases_persist_successful_semantic_validation(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1,2,3,4,5,6,7,8",
            "-RunId",
            "all-case-semantics",
        )

        rows = self.read_rows("all-case-semantics")
        diagnostics = [
            Path(row["diagnostics"]).read_text(encoding="utf-8-sig") for row in rows
        ]
        self.assertEqual(
            result.returncode,
            0,
            result.stdout + result.stderr + repr(rows) + repr(diagnostics),
        )
        self.assertEqual(len(rows), 8)
        self.assertTrue(all("case_validation_ok" in row for row in rows))
        self.assertTrue(all(row["case_validation_ok"] == "True" for row in rows))

    def test_accepts_realistic_outer_cache_diagnosis_command(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "7",
            "-RunId",
            "cache-diagnosis-outer",
            environment={"PILOT_STUB_REALISTIC_DIAGNOSIS_COMMAND": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            self.read_rows("cache-diagnosis-outer")[0]["case_validation_ok"],
            "True",
        )

    def test_accepts_comma_delimited_cases_on_windows_powershell(self) -> None:
        result = self.run_runner("-Mode", "all", "-Cases", "1,3", "-RunId", "binding")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.read_rows("binding")), 4)

    def test_rejects_case_outside_supported_range(self) -> None:
        result = self.run_runner("-Mode", "baseline", "-Cases", "9", "-RunId", "range")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("1 through 8", result.stderr)

    def test_sends_quoted_prompt_through_stdin(self) -> None:
        result = self.run_runner("-Mode", "baseline", "-Cases", "3", "-RunId", "quoted")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        captured = self.result_dir("quoted").glob("*/captured-prompt.txt")
        self.assertIn('"Hello, <name>!"', next(captured).read_text(encoding="utf-8"))

    def test_separates_stderr_from_json_events(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "diagnostic",
            environment={"PILOT_STUB_DIAGNOSTIC": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        row = self.read_rows("diagnostic")[0]
        event_lines = Path(row["events"]).read_text(encoding="utf-8-sig").splitlines()
        self.assertTrue(all(json.loads(line) for line in event_lines if line.strip()))
        self.assertIn("stub diagnostic", Path(row["diagnostics"]).read_text(encoding="utf-8-sig"))

    def test_invalid_json_event_makes_runner_fail(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "invalid-json",
            environment={"PILOT_STUB_INVALID_JSON": "1"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("invalid-json")[0]["event_validation_ok"], "False")

    def test_child_exit_failure_propagates_after_summary(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "child-failure",
            environment={"PILOT_STUB_EXIT_CODE": "2"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("child-failure")[0]["exit_code"], "2")

    def test_each_mode_receives_a_pristine_isolated_workspace(self) -> None:
        result = self.run_runner("-Mode", "all", "-Cases", "3", "-RunId", "isolation")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.read_rows("isolation")
        workspaces = [Path(row["workspace"]) for row in rows]
        self.assertEqual(len(set(workspaces)), 2)
        for workspace in workspaces:
            self.assertTrue(workspace.joinpath("work", "case-03", "greeting.py").is_file())
            self.assertTrue(workspace.joinpath("work", "case-03", "test_greeting.py").is_file())

    def test_routes_representative_cases_through_wrapper_with_aggregate_evidence(self) -> None:
        expected_routes = {
            "01-query": ["runner"],
            "03-small-implementation": ["worker", "reviewer"],
            "07-root-cause": ["deep-reasoner", "worker", "reviewer"],
        }

        result = self.run_runner("-Mode", "all", "-Cases", "1,3,7", "-RunId", "routes")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.read_rows("routes")
        self.assertEqual(len(rows), 6)
        self.assertEqual(len({row["workspace"] for row in rows}), 6)
        for row in rows:
            self.assertTrue(Path(row["final"]).read_text(encoding="utf-8-sig").strip())
            self.assertEqual(row["case_validation_ok"], "True")
            if row["mode"] == "baseline":
                invocation = json.loads(
                    Path(row["final"]).with_name("captured-invocation.json").read_text(encoding="utf-8")
                )
                self.assertEqual(
                    invocation,
                    {
                        "model": "gpt-5.6-sol",
                        "reasoning_effort": "high",
                        "sandbox": "workspace-write",
                        "role_session": False,
                    },
                )
                continue
            summary_path = Path(row["final"]).with_name("route-summary.json")
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["base_route"], expected_routes[row["case"]])
            self.assertEqual(row["recovery_count"], "0")
            dispatches = [
                json.loads(line)
                for line in Path(row["telemetry"]).read_text(encoding="utf-8-sig").splitlines()
                if line.strip()
            ]
            self.assertEqual(
                [entry["requested_role"] for entry in dispatches],
                expected_routes[row["case"]],
            )

    def test_p2_profile_changes_only_orchestrated_case_three_role_tuples(self) -> None:
        result = self.run_runner(
            "-Mode",
            "all",
            "-Cases",
            "3",
            "-RoleProfile",
            "p2-worker-luna-reviewer-medium",
            "-RunId",
            "profile-p2-case-three",
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.read_rows("profile-p2-case-three")
        baseline = next(row for row in rows if row["mode"] == "baseline")
        baseline_capture = json.loads(
            Path(baseline["final"])
            .with_name("captured-invocation.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(
            baseline_capture,
            {
                "model": "gpt-5.6-sol",
                "reasoning_effort": "high",
                "sandbox": "workspace-write",
                "role_session": False,
            },
        )
        orchestrated = next(row for row in rows if row["mode"] == "orchestrated")
        dispatches = [
            json.loads(line)
            for line in Path(orchestrated["telemetry"])
            .read_text(encoding="utf-8-sig")
            .splitlines()
            if line.strip()
        ]
        self.assertEqual(
            [(entry["requested_role"], entry["model"], entry["reasoning_effort"], entry["sandbox"])
            for entry in dispatches],
            [
                ("worker", "gpt-5.6-luna", "medium", "workspace-write"),
                ("reviewer", "gpt-5.6-terra", "medium", "read-only"),
            ],
        )
        self.assertEqual(baseline["orchestrated_profile_name"], "")
        self.assertEqual(baseline["orchestrated_profile_sha256"], "")
        self.assertEqual(baseline["orchestrated_profile_tuples"], "")
        self.assertEqual(baseline["baseline_model"], "gpt-5.6-sol")
        self.assertEqual(baseline["baseline_reasoning_effort"], "high")
        self.assertEqual(baseline["baseline_sandbox"], "workspace-write")
        self.assertEqual(baseline["baseline_profile_override"], "False")
        self.assertEqual(orchestrated["orchestrated_profile_name"], "p2-worker-luna-reviewer-medium")
        self.assertRegex(orchestrated["orchestrated_profile_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(orchestrated["baseline_model"], "")
        acceptance = json.loads(
            self.result_dir("profile-p2-case-three").joinpath("acceptance.json").read_text(
                encoding="utf-8-sig"
            )
        )
        self.assertEqual(
            acceptance["role_profiles"]["orchestrated"]["name"],
            "p2-worker-luna-reviewer-medium",
        )
        self.assertEqual(
            acceptance["role_profiles"]["orchestrated"]["sha256"],
            orchestrated["orchestrated_profile_sha256"],
        )
        self.assertEqual(acceptance["role_profiles"]["baseline"]["profile_override"], False)
        for dispatch in dispatches:
            capture = json.loads(
                Path(orchestrated["telemetry"])
                .parent.joinpath(
                    f"dispatch-{dispatches.index(dispatch) + 1:02d}-{dispatch['requested_role']}",
                    "captured-invocation.json",
                )
                .read_text(encoding="utf-8")
            )
            self.assertEqual(
                (capture["model"], capture["reasoning_effort"], capture["sandbox"]),
                (dispatch["model"], dispatch["reasoning_effort"], dispatch["sandbox"]),
            )

    def test_explicit_default_profile_preserves_case_three_contract(self) -> None:
        result = self.run_runner(
            "-Mode",
            "all",
            "-Cases",
            "3",
            "-RoleProfile",
            "default",
            "-RunId",
            "profile-default-case-three",
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.read_rows("profile-default-case-three")
        self.assertTrue(all(row["telemetry_validation_ok"] == "True" for row in rows))
        orchestrated = next(row for row in rows if row["mode"] == "orchestrated")
        dispatches = [
            json.loads(line)
            for line in Path(orchestrated["telemetry"])
            .read_text(encoding="utf-8-sig")
            .splitlines()
            if line.strip()
        ]
        self.assertEqual(
            [(entry["requested_role"], entry["model"], entry["reasoning_effort"], entry["sandbox"])
            for entry in dispatches],
            [
                ("worker", "gpt-5.6-terra", "medium", "workspace-write"),
                ("reviewer", "gpt-5.6-terra", "high", "read-only"),
            ],
        )

    def test_rejects_nondefault_or_unknown_profile_before_baseline_fixture_dispatch(self) -> None:
        rejected_profiles = (
            "p2-worker-luna-reviewer-medium",
            "custom-model",
            "..\\profile-injection",
        )
        for index, profile in enumerate(rejected_profiles):
            with self.subTest(profile=profile):
                run_id = f"profile-baseline-reject-{index}"
                result = self.run_runner(
                    "-Mode",
                    "baseline",
                    "-Cases",
                    "3",
                    "-RoleProfile",
                    profile,
                    "-RunId",
                    run_id,
                )

                self.assertNotEqual(result.returncode, 0)
                captures = list(self.result_dir(run_id).rglob("captured-invocation.json"))
                self.assertEqual(captures, [])

    def test_rejects_unknown_profile_before_all_mode_fixture_dispatch(self) -> None:
        result = self.run_runner(
            "-Mode",
            "all",
            "-Cases",
            "3",
            "-RoleProfile",
            "default,p2-worker-luna-reviewer-medium",
            "-RunId",
            "profile-mixed-reject",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            list(self.result_dir("profile-mixed-reject").rglob("captured-invocation.json")),
            [],
        )

    def test_wrapper_failure_makes_aggregate_run_fail_after_writing_summary(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases", "1,3",
            "-RunId",
            "wrapper-failure",
            environment={"PILOT_STUB_INVALID_REVIEWER_JSON": "1"},
        )

        self.assertEqual(result.returncode, 1)
        rows = self.read_rows("wrapper-failure")
        self.assertEqual(len(rows), 2)
        row = next(entry for entry in rows if entry["case"] == "03-small-implementation")
        self.assertEqual(row["exit_code"], "1")
        self.assertEqual(row["recovery_count"], "0")
        self.assertEqual(row["final_validation_ok"], "False")

    def test_records_single_wrapper_recovery(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases", "3",
            "-RunId", "recovery",
            environment={"PILOT_STUB_REVIEWER_VERDICTS": "changes_required,approved"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        row = self.read_rows("recovery")[0]
        self.assertEqual(row["recovery_count"], "1")
        dispatches = Path(row["telemetry"]).read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(len([line for line in dispatches if line.strip()]), 4)

    def assert_wrapper_summary_fault_fails_closed(self, fault: str) -> None:
        self.replace_wrapper_with_summary_fault(fault)

        result = self.run_runner(
            "-Mode", "orchestrated",
            "-Cases", "1",
            "-RunId", f"summary-{fault}",
        )

        self.assertEqual(result.returncode, 1)
        row = self.read_rows(f"summary-{fault}")[0]
        self.assertEqual(row["exit_code"], "1")
        self.assertEqual(row["event_validation_ok"], "True")
        self.assertEqual(row["final_validation_ok"], "True")
        self.assertEqual(row["telemetry_validation_ok"], "False")

    def test_missing_wrapper_summary_fails_closed_with_other_artifacts_valid(self) -> None:
        self.assert_wrapper_summary_fault_fails_closed("missing")

    def test_malformed_wrapper_summary_fails_closed_with_other_artifacts_valid(self) -> None:
        self.assert_wrapper_summary_fault_fails_closed("malformed")

    def test_utf8_boundary_preflight_rejects_inexact_readme(self) -> None:
        self.write_readme(BOUNDARIES[:-1])

        result = self.run_runner("-Mode", "baseline", "-Cases", "1", "-RunId", "utf8")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("boundary", result.stderr.lower())
