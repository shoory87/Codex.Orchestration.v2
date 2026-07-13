from __future__ import annotations

from pathlib import Path

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase


class PilotEvaluationRouteTests(PilotEvaluationTestCase):
    def assert_telemetry_failure(self, run_id: str, environment: dict[str, str]) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "3",
            "-RunId",
            run_id,
            environment=environment,
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows(run_id)[0]["telemetry_validation_ok"], "False")

    def test_independent_git_workspace_diff_does_not_dirty_source(self) -> None:
        source_before = self.git("status", "--short").stdout

        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "git-isolation",
            environment={"PILOT_STUB_TRACKED_CHANGE": "1"},
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        workspace = Path(self.read_rows("git-isolation")[0]["workspace"])
        self.assertEqual(self.git("status", "--short", cwd=workspace).stdout, " M README.md\n")
        self.assertEqual(self.git("status", "--short").stdout, source_before)

    def test_rejects_tampered_route_summary_and_dispatch_telemetry(self) -> None:
        self.replace_wrapper_with_artifact_faults()
        faults = (
            "summary-missing-field",
            "summary-wrong-type",
            "summary-wrong-base-route",
            "summary-wrong-actual-route",
            "summary-recovery-mismatch",
            "summary-wrong-artifact",
            "dispatch-missing-field",
            "dispatch-wrong-type",
            "dispatch-wrong-role",
            "dispatch-wrong-order",
            "dispatch-wrong-count",
            "dispatch-wrong-tuple",
            "dispatch-duplicate-thread",
            "dispatch-invalid-timestamp",
            "dispatch-overlap",
            "dispatch-wrong-completion",
            "dispatch-wrong-exit",
            "dispatch-blank-rollout",
            "dispatch-missing-rollout",
        )
        for index, fault in enumerate(faults):
            with self.subTest(fault=fault):
                run_id = f"artifact-{index:02d}"

                result = self.run_runner(
                    "-Mode",
                    "orchestrated",
                    "-Cases",
                    "3",
                    "-RunId",
                    run_id,
                    environment={"PILOT_STUB_ARTIFACT_FAULT": fault},
                )

                if fault == "dispatch-reparse-rollout" and next(
                    self.result_dir(run_id).glob("*/reparse-unsupported.txt"), None
                ) is not None:
                    self.skipTest("junction creation is unavailable on this platform")

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.read_rows(run_id)[0]["telemetry_validation_ok"], "False")

    def test_rejects_tampered_persisted_rollouts(self) -> None:
        self.replace_wrapper_with_artifact_faults()
        faults = (
            "dispatch-outside-rollout",
            "dispatch-wrong-existing-rollout",
            "dispatch-malformed-rollout",
            "dispatch-thread-mismatch",
            "dispatch-session-id-mismatch",
            "dispatch-rollout-model",
            "dispatch-rollout-effort",
            "dispatch-rollout-sandbox",
            "dispatch-rollout-completion",
            "dispatch-rollout-started",
            "dispatch-rollout-completed",
            "dispatch-ephemeral",
            "dispatch-payload-after-outer",
            "dispatch-oversized-line",
            "dispatch-excessive-records",
            "dispatch-reparse-rollout",
        )
        for index, fault in enumerate(faults):
            with self.subTest(fault=fault):
                run_id = f"rollout-{index:02d}"

                result = self.run_runner(
                    "-Mode",
                    "orchestrated",
                    "-Cases",
                    "3",
                    "-RunId",
                    run_id,
                    environment={"PILOT_STUB_ARTIFACT_FAULT": fault},
                )

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                row = self.read_rows(run_id)[0]
                self.assertEqual(row["telemetry_validation_ok"], "False")
                diagnostics = Path(row["diagnostics"]).read_text(encoding="utf-8-sig")
                self.assertIn("Wrapper telemetry invalid", diagnostics)

    def test_rejects_wrong_model(self) -> None:
        self.assert_telemetry_failure("route-model", {"PILOT_STUB_MODEL_OVERRIDE": "wrong-model"})

    def test_rejects_wrong_reasoning_effort(self) -> None:
        self.assert_telemetry_failure("route-effort", {"PILOT_STUB_EFFORT_OVERRIDE": "wrong-effort"})

    def test_rejects_wrong_sandbox(self) -> None:
        self.assert_telemetry_failure("route-sandbox", {"PILOT_STUB_SANDBOX_OVERRIDE": "wrong-sandbox"})

    def test_p2_profile_rejects_a_default_worker_tuple_in_dispatch_and_rollout(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "3",
            "-RoleProfile",
            "p2-worker-luna-reviewer-medium",
            "-RunId",
            "p2-default-worker-tuple",
            environment={"PILOT_STUB_MODEL_OVERRIDE": "gpt-5.6-terra"},
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.read_rows("p2-default-worker-tuple")[0]
        self.assertEqual(row["telemetry_validation_ok"], "False")
        self.assertIn(
            "tuple is invalid",
            Path(row["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_accepts_orchestrated_role_events_without_terminal_thread_id_when_rollouts_bind(self) -> None:
        result = self.run_runner(
            "-Mode", "orchestrated", "-Cases", "3", "-RunId", "terminal-without-thread-id",
            environment={"PILOT_STUB_OMIT_COMPLETED_THREAD_ID": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read_rows("terminal-without-thread-id")[0]["telemetry_validation_ok"], "True")

    def test_accepts_baseline_event_without_terminal_thread_id_when_exactly_one_final_event_exists(self) -> None:
        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "1", "-RunId", "baseline-terminal-without-thread-id",
            environment={"PILOT_STUB_OMIT_COMPLETED_THREAD_ID": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        row = self.read_rows("baseline-terminal-without-thread-id")[0]
        self.assertEqual(row["event_validation_ok"], "True")

    def test_rejects_invalid_baseline_terminal_event_sequences(self) -> None:
        invalid_streams = (
            ("duplicate-start", {"PILOT_STUB_OMIT_COMPLETED_THREAD_ID": "1", "PILOT_STUB_DUPLICATE_THREAD_STARTED": "1"}),
            ("missing-terminal", {"PILOT_STUB_OMIT_TURN_COMPLETED": "1"}),
            ("duplicate-terminal", {"PILOT_STUB_DUPLICATE_TURN_COMPLETED": "1"}),
            ("event-after-terminal", {"PILOT_STUB_EVENT_AFTER_TURN_COMPLETED": "1"}),
            ("wrong-terminal-id", {"PILOT_STUB_COMPLETED_THREAD_ID": "wrong-thread"}),
            ("blank-terminal-id", {"PILOT_STUB_COMPLETED_THREAD_ID_KIND": "blank"}),
            ("number-terminal-id", {"PILOT_STUB_COMPLETED_THREAD_ID_KIND": "number"}),
        )
        for name, environment in invalid_streams:
            with self.subTest(name=name):
                run_id = f"invalid-baseline-{name}"
                result = self.run_runner(
                    "-Mode", "baseline", "-Cases", "1", "-RunId", run_id,
                    environment=environment,
                )

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.read_rows(run_id)[0]["event_validation_ok"], "False")

    def test_writes_non_sensitive_phase_diagnostics(self) -> None:
        result = self.run_runner(
            "-Mode", "all", "-Cases", "1", "-RunId", "phase-diagnostics",
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        diagnostics = self.result_dir("phase-diagnostics").joinpath("phase-diagnostics.log").read_text(
            encoding="utf-8-sig"
        )
        for phase in (
            "child-invocation-start",
            "child-invocation-complete",
            "validation-start",
            "validation-complete",
            "summary-start",
            "summary-complete",
        ):
            self.assertIn(f"phase={phase}", diagnostics)
        self.assertIn("utc=", diagnostics)
        self.assertIn("elapsed_ms=", diagnostics)
        self.assertIn("mode=baseline case=01-query route=direct", diagnostics)
        self.assertIn("mode=orchestrated case=01-query route=runner", diagnostics)
        self.assertIn("exit_code=0", diagnostics)
        self.assertIn("event_count=", diagnostics)
        self.assertNotIn("Do not spawn or use subagents", diagnostics)

    def test_accepts_orchestrated_route_with_fresh_unrelated_locked_rollout(self) -> None:
        result = self.run_runner(
            "-Mode", "orchestrated", "-Cases", "3", "-RunId", "unrelated-locked-rollout",
            environment={
                "PILOT_STUB_UNRELATED_ROLLOUT": "1",
                "PILOT_STUB_UNRELATED_LOCKED_ROLLOUT": "1",
            },
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read_rows("unrelated-locked-rollout")[0]["telemetry_validation_ok"], "True")

    def test_rejects_orchestrated_route_when_a_locked_rollout_matches_started_thread(self) -> None:
        result = self.run_runner(
            "-Mode", "orchestrated", "-Cases", "3", "-RunId", "target-locked-rollout",
            environment={"PILOT_STUB_TARGET_LOCKED_ROLLOUT": "1"},
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.read_rows("target-locked-rollout")[0]
        self.assertEqual(row["telemetry_validation_ok"], "False")
        self.assertIn(
            "target matching",
            Path(row["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_propagates_timestamp_failure_after_validating_failure_telemetry_field(self) -> None:
        result = self.run_runner(
            "-Mode",
            "orchestrated",
            "-Cases",
            "3",
            "-Gate",
            "none",
            "-RunId",
            "failure-telemetry",
            environment={"PILOT_STUB_TIMESTAMP_MODE": "invalid"},
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.read_rows("failure-telemetry")[0]
        self.assertEqual(row["telemetry_validation_ok"], "False")
        diagnostics = Path(row["diagnostics"]).read_text(encoding="utf-8-sig")
        self.assertIn("timestamp", diagnostics.lower())
        self.assertIn("Wrapper telemetry invalid: dispatch 0 reports a failure.", diagnostics)

    def test_empty_final_response_makes_runner_fail(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "1",
            "-RunId",
            "missing-final",
            environment={"PILOT_STUB_OMIT_FINAL": "1"},
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read_rows("missing-final")[0]["final_validation_ok"], "False")

    def test_allows_python_cache_only_inside_expected_case_directory(self) -> None:
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "3",
            "-RunId",
            "local-pycache",
            environment={"PILOT_STUB_SEMANTIC_FAULT": "case-03-local-pycache"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.read_rows("local-pycache")[0]["case_validation_ok"], "True")

    def test_valid_artifacts_fail_when_case_semantics_are_wrong(self) -> None:
        faults = (
            (1, "case-01-output"),
            (2, "case-02-output"),
            (2, "case-02-not-clean"),
            (3, "case-03-outside-write"),
            (3, "case-03-pycache-outside"),
            (4, "case-04-events-omitted"),
            (4, "case-04-events-reordered"),
            (4, "case-04-unrelated-tests"),
            (4, "case-04-path-echo-tests"),
            (4, "case-04-reversed-divide"),
            (5, "case-05-test-count"),
            (6, "case-06-duplication"),
            (6, "case-06-events-omitted"),
            (6, "case-06-events-reordered"),
            (6, "case-06-unrelated-tests"),
            (7, "case-07-events-omitted"),
            (7, "case-07-events-reordered"),
            (7, "case-07-unrelated-tests"),
            (7, "case-07-diagnosis-keyword"),
            (7, "case-07-diagnosis-json-echo"),
            (7, "case-07-diagnosis-python-no-import"),
            (7, "case-07-diagnosis-fabricated-json"),
            (7, "case-07-diagnosis-partial-sequence"),
            (7, "case-07-diagnosis-local-path"),
            (7, "case-07-diagnosis-relative-path"),
            (7, "case-07-diagnosis-chained"),
            (7, "case-07-trivial-test"),
            (7, "case-07-decoupled-constants"),
            (8, "case-08-trivial-test"),
            (8, "case-08-fake-valueerror-call"),
            (8, "case-08-decoupled-assertions"),
            (8, "case-08-wrong-field-mutations"),
            (8, "case-08-tautological-balances"),
            (8, "case-08-decoupled-transfer-calls"),
            (8, "case-08-reversed-negative-guard"),
            (8, "case-08-reversed-insufficient-guard"),
        )
        for index, (case, fault) in enumerate(faults):
            with self.subTest(case=case, fault=fault):
                run_id = f"semantic-{index:02d}-{case:02d}"
                mode = "orchestrated" if case in (1, 3) else "baseline"

                result = self.run_runner(
                    "-Mode",
                    mode,
                    "-Cases",
                    str(case),
                    "-RunId",
                    run_id,
                    environment={"PILOT_STUB_SEMANTIC_FAULT": fault},
                )

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                row = self.read_rows(run_id)[0]
                self.assertEqual(row["event_validation_ok"], "True")
                self.assertEqual(row["final_validation_ok"], "True")
                self.assertEqual(row["telemetry_validation_ok"], "True")
                self.assertEqual(row["case_validation_ok"], "False")

    def test_case_four_rejects_reversed_division_with_passing_unrelated_event_claims(self) -> None:
        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "4", "-RunId", "case-four-reversed",
            environment={"PILOT_STUB_SEMANTIC_FAULT": "case-04-reversed-divide"},
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.read_rows("case-four-reversed")[0]
        self.assertEqual(row["event_validation_ok"], "True")
        self.assertEqual(row["final_validation_ok"], "True")
        self.assertEqual(row["telemetry_validation_ok"], "True")
        self.assertEqual(row["case_validation_ok"], "False")

    def test_requires_green_process_evidence_for_every_implementation_case(self) -> None:
        faults = tuple(
            (case, f"case-{case:02d}-green-{kind}")
            for case in (3, 5, 8)
            for kind in ("omitted", "failing")
        ) + ((3, "case-03-green-reviewer-chain"),)
        for case, fault in faults:
            with self.subTest(case=case, fault=fault):
                run_id = f"green-evidence-{case:02d}-{fault.rsplit('-', 1)[1]}"
                mode = "orchestrated" if case == 3 else "baseline"

                result = self.run_runner(
                    "-Mode", mode, "-Cases", str(case), "-RunId", run_id,
                    environment={"PILOT_STUB_SEMANTIC_FAULT": fault},
                )

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                row = self.read_rows(run_id)[0]
                self.assertEqual(row["telemetry_validation_ok"], "True")
                self.assertEqual(row["case_validation_ok"], "False")

    def test_accepts_realistic_outer_powershell_unittest_events_for_all_cases(self) -> None:
        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "3,4,5,6,7,8", "-RunId", "real-test-events",
            environment={"PILOT_STUB_REALISTIC_TEST_COMMANDS": "1"},
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = self.read_rows("real-test-events")
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(row["case_validation_ok"] == "True" for row in rows))
