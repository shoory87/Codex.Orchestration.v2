from __future__ import annotations

import codecs
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import TypedDict

from tests.pilot_evaluation_test_support import (
    AGENTS,
    DEVELOPER_INSTRUCTIONS,
)
from tests.wrapper_test_support import WrapperTestCase


class RoleResult(TypedDict):
    role: str
    thread_id: str
    model: str
    reasoning_effort: str
    sandbox: str
    completion: str
    exit_code: int
    valid: bool
    events: str
    diagnostics: str
    final: str
    source_rollout: str
    started_at: str
    completed_at: str
    output_schema: str


class HarnessPayload(TypedDict):
    result: RoleResult
    environment_after: dict[str, str]
    output_encoding_before: str
    output_encoding_after: str


class WrapperRoleSessionTests(WrapperTestCase):
    def _role_result(self, process: subprocess.CompletedProcess[str]) -> HarnessPayload:
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def _assert_invalid(self, environment: dict[str, str]) -> RoleResult:
        payload = self._role_result(self.run_role_session(environment=environment))
        self.assertFalse(payload["result"]["valid"])
        return payload["result"]

    def _symlink_or_skip(self, link: Path, target: Path, *, directory: bool = False) -> None:
        try:
            link.symlink_to(target, target_is_directory=directory)
        except OSError as error:
            self.skipTest(f"symbolic links are unavailable on this Windows host: {error}")

    def _directory_link_or_skip(self, link: Path, target: Path) -> None:
        try:
            link.symlink_to(target, target_is_directory=True)
            return
        except OSError as symlink_error:
            environment = os.environ.copy()
            environment["PILOT_JUNCTION_LINK"] = str(link)
            environment["PILOT_JUNCTION_TARGET"] = str(target)
            junction = subprocess.run(
                (
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "New-Item -ItemType Junction -Path $env:PILOT_JUNCTION_LINK "
                    "-Target $env:PILOT_JUNCTION_TARGET -ErrorAction Stop | Out-Null",
                ),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
            )
            if junction.returncode == 0:
                return
            self.skipTest(
                "symbolic links and junctions are unavailable on this Windows host: "
                f"symlink={symlink_error}; junction={junction.stderr.strip()}"
            )

    def _subst_alias_or_skip(self, target: Path) -> Path:
        for letter in "ZYXWVUTSRQPONMLKJIHGFED":
            alias = Path(f"{letter}:\\")
            if alias.exists():
                continue
            mapped = subprocess.run(
                ("subst", f"{letter}:", str(target)),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
            )
            if mapped.returncode == 0:
                self.addCleanup(
                    subprocess.run,
                    ("subst", f"{letter}:", "/D"),
                    check=False,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                )
                return alias
        self.skipTest("Windows SUBST aliases are unavailable; physical-path alias coverage skipped")

    def test_passes_exact_contract_and_isolates_environment_for_every_role(self) -> None:
        for role, (model, effort, sandbox) in AGENTS.items():
            with self.subTest(role=role):
                output = self.artifact_path(role)
                payload = self._role_result(self.run_role_session(role, output_directory=output))
                captured = self.read_role_capture(output)

                self.assertTrue(payload["result"]["valid"])
                self.assertEqual(captured["model"], model)
                self.assertEqual(captured["reasoning_effort"], effort)
                self.assertEqual(captured["sandbox"], sandbox)
                self.assertFalse(captured["ignore_user_config"])
                self.assertTrue(captured["strict_config"])
                self.assertEqual(captured["color"], "never")
                self.assertFalse(captured["environment"]["CODEX_INTERNAL_ORIGINATOR_OVERRIDE_PRESENT"])
                self.assertFalse(captured["environment"]["CODEX_THREAD_ID_PRESENT"])
                self.assertFalse(captured["environment"]["CODEX_PERMISSION_PROFILE_PRESENT"])

    def test_prompt_preserves_utf8_instructions_and_bounded_context(self) -> None:
        output = self.artifact_path("utf8")
        task = "원본 작업: README를 확인하세요."
        context = "검증된 상류 결과만 전달합니다."

        self._role_result(
            self.run_role_session(
                task_prompt=task,
                upstream_context=context,
                output_directory=output,
            )
        )

        prompt = output.joinpath("captured-prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Do not spawn or use subagents. Act only as the requested role.", prompt)
        self.assertIn(DEVELOPER_INSTRUCTIONS["runner"], prompt)
        self.assertIn(f"Original task:\n{task}", prompt)
        self.assertIn(f"Upstream context:\n{context}", prompt)

    def test_empty_upstream_context_is_rendered_as_none(self) -> None:
        output = self.artifact_path("no-context")

        self._role_result(self.run_role_session(output_directory=output))

        prompt = output.joinpath("captured-prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Upstream context:\nNone.", prompt)

    def test_artifacts_are_confined_to_owned_output_directory(self) -> None:
        output = self.artifact_path("owned")

        result = self._role_result(self.run_role_session(output_directory=output))["result"]

        owned = output.resolve()
        for field in ("events", "diagnostics", "final"):
            self.assertTrue(Path(result[field]).resolve().is_relative_to(owned), field)

    def test_restores_parent_environment_after_invocation(self) -> None:
        payload = self._role_result(self.run_role_session())

        for name, value in payload["environment_after"].items():
            self.assertEqual(value, f"parent-{name}")
        self.assertEqual(payload["output_encoding_after"], payload["output_encoding_before"])

    def test_restores_output_encoding_after_failing_child(self) -> None:
        payload = self._role_result(
            self.run_role_session(environment={"PILOT_STUB_EXIT_CODE": "7"})
        )

        self.assertFalse(payload["result"]["valid"])
        self.assertEqual(payload["result"]["exit_code"], 7)
        self.assertEqual(payload["output_encoding_after"], payload["output_encoding_before"])

    def test_passes_optional_output_schema(self) -> None:
        schema = self.root / "reviewer-output.schema.json"
        schema.write_text("{}\n", encoding="utf-8")
        output = self.artifact_path("schema")

        payload = self._role_result(
            self.run_role_session(
                "reviewer",
                output_directory=output,
                output_schema=schema,
            )
        )

        captured = self.read_role_capture(output)
        final = json.loads(Path(payload["result"]["final"]).read_text(encoding="utf-8"))
        self.assertEqual(Path(captured["output_schema"]).resolve(), schema.resolve())
        self.assertEqual(final["verdict"], "approved")

    def test_keeps_stderr_out_of_json_events(self) -> None:
        output = self.artifact_path("diagnostic")

        result = self._role_result(
            self.run_role_session(
                output_directory=output,
                environment={"PILOT_STUB_DIAGNOSTIC": "1"},
            )
        )["result"]

        events = Path(result["events"]).read_bytes()
        self.assertFalse(events.startswith(codecs.BOM_UTF8))
        event_lines = events.decode("utf-8").splitlines()
        self.assertTrue(all(json.loads(line) for line in event_lines if line.strip()))
        self.assertIn("stub diagnostic", Path(result["diagnostics"]).read_text(encoding="utf-8-sig"))

    def test_uses_an_external_trusted_executable_when_path_and_cwd_have_a_local_shadow(self) -> None:
        local_bin = self.root / "bin"
        local_bin.mkdir()
        marker = self.root / "untrusted-codex-ran.txt"
        local_bin.joinpath("codex.cmd").write_text(
            "@echo off\r\n"
            f'echo untrusted>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        path = os.pathsep.join((str(local_bin), str(self.bin_dir), os.environ["PATH"]))

        payload = self._role_result(
            self.run_role_session(
                output_directory=self.artifact_path("trusted-executable"),
                environment={"PATH": path},
                cwd=self.root,
            )
        )

        self.assertTrue(payload["result"]["valid"])
        self.assertFalse(marker.exists())

    def test_uses_an_external_trusted_executable_when_controller_cwd_has_a_local_shadow(self) -> None:
        controller_cwd = self.root.parent / f"{self.root.name}-controller-cwd"
        local_bin = controller_cwd / "bin"
        local_bin.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, controller_cwd, ignore_errors=True)
        marker = controller_cwd / "untrusted-codex-ran.txt"
        local_bin.joinpath("codex.cmd").write_text(
            "@echo off\r\n"
            f'echo untrusted>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        path = os.pathsep.join((str(local_bin), str(self.bin_dir), os.environ["PATH"]))

        payload = self._role_result(
            self.run_role_session(
                output_directory=self.artifact_path("trusted-controller-cwd-executable"),
                environment={"PATH": path},
                cwd=controller_cwd,
            )
        )

        self.assertTrue(payload["result"]["valid"])
        self.assertFalse(marker.exists())

    def test_rejects_reparse_alias_before_using_external_trusted_executable(self) -> None:
        alias_bin = self.root.parent / f"{self.root.name}-codex-alias-bin"
        alias_bin.mkdir()
        self.addCleanup(shutil.rmtree, alias_bin, ignore_errors=True)
        marker = alias_bin / "untrusted-codex-ran.txt"
        malicious_target = alias_bin / "malicious.cmd"
        malicious_target.write_text(
            "@echo off\r\n"
            f'echo untrusted>"{marker}"\r\n'
            "exit /b 99\r\n",
            encoding="utf-8",
        )
        self._symlink_or_skip(alias_bin / "codex.cmd", malicious_target)
        path = os.pathsep.join((str(alias_bin), str(self.bin_dir), os.environ["PATH"]))

        payload = self._role_result(
            self.run_role_session(
                output_directory=self.artifact_path("trusted-after-alias"),
                environment={"PATH": path},
                cwd=self.root,
            )
        )

        self.assertTrue(payload["result"]["valid"])
        self.assertFalse(marker.exists())

    def test_rejects_duplicate_missing_and_mismatched_terminal_event_evidence(self) -> None:
        cases = (
            ("duplicate-start", {"PILOT_STUB_DUPLICATE_THREAD_STARTED": "1"}, "exactly one"),
            ("missing-terminal", {"PILOT_STUB_OMIT_TURN_COMPLETED": "1"}, "turn.completed"),
            ("duplicate-terminal", {"PILOT_STUB_DUPLICATE_TURN_COMPLETED": "1"}, "exactly one"),
            ("nonterminal-completion", {"PILOT_STUB_EVENT_AFTER_TURN_COMPLETED": "1"}, "final event"),
            (
                "mismatched-terminal-thread",
                {"PILOT_STUB_COMPLETED_THREAD_ID": "wrong-thread"},
                "thread",
            ),
            (
                "mismatched-rollout-thread",
                {"PILOT_STUB_THREAD_ID": "rollout-thread", "PILOT_STUB_EVENT_THREAD_ID": "event-thread"},
                "rollout",
            ),
        )
        for name, environment, diagnostic in cases:
            with self.subTest(name=name):
                output = self.fresh_artifact_path(name)
                result = self._role_result(
                    self.run_role_session(output_directory=output, environment=environment)
                )["result"]

                self.assertFalse(result["valid"])
                self.assertIn(
                    diagnostic,
                    Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
                )

    def test_accepts_terminal_without_thread_id_when_started_thread_has_strict_rollout(self) -> None:
        result = self._role_result(
            self.run_role_session(environment={"PILOT_STUB_OMIT_COMPLETED_THREAD_ID": "1"})
        )["result"]

        self.assertTrue(result["valid"])
        self.assertTrue(result["source_rollout"])

    def test_rejects_terminal_without_thread_id_when_rollout_does_not_bind_started_thread(self) -> None:
        result = self._role_result(
            self.run_role_session(
                environment={
                    "PILOT_STUB_OMIT_COMPLETED_THREAD_ID": "1",
                    "PILOT_STUB_SESSION_ID": "wrong-session",
                }
            )
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")

    def test_skips_a_fresh_unrelated_locked_rollout_and_keeps_matching_evidence(self) -> None:
        result = self._role_result(
            self.run_role_session(
                environment={
                    "PILOT_STUB_UNRELATED_ROLLOUT": "1",
                    "PILOT_STUB_UNRELATED_LOCKED_ROLLOUT": "1",
                }
            )
        )["result"]

        self.assertTrue(result["valid"])
        self.assertTrue(result["source_rollout"])

    def test_rejects_a_locked_rollout_that_matches_the_started_thread(self) -> None:
        result = self._role_result(
            self.run_role_session(environment={"PILOT_STUB_TARGET_LOCKED_ROLLOUT": "1"})
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertIn(
            "target",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_rejects_unknown_role(self) -> None:
        result = self.run_role_session("unknown")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown", result.stderr.lower())

    def test_rejects_missing_contract_file(self) -> None:
        self.root.joinpath(".codex", "agents", "runner.toml").unlink()

        result = self.run_role_session()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing", result.stderr.lower())

    def test_rejects_missing_contract_key(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract.write_text(
            contract.read_text(encoding="utf-8").replace('model = "gpt-5.6-luna"\n', ""),
            encoding="utf-8",
        )

        result = self.run_role_session()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("model", result.stderr.lower())

    def test_rejects_blank_and_nonstring_name_or_description_before_dispatch(self) -> None:
        replacements = (
            ('name = "runner"', 'name = ""', "name"),
            ('name = "runner"', "name = 7", "name"),
            ('description = "Fixture contract for runner."', 'description = ""', "description"),
            ('description = "Fixture contract for runner."', "description = 7", "description"),
        )
        for before, after, field in replacements:
            with self.subTest(after=after):
                contract = self.root / ".codex" / "agents" / "runner.toml"
                contract.write_text(
                    contract.read_text(encoding="utf-8").replace(before, after),
                    encoding="utf-8",
                )
                output = self.fresh_artifact_path(f"invalid-{field}")

                result = self.run_role_session(output_directory=output)

                self.assertNotEqual(result.returncode, 0)
                self.assertIn(field, result.stderr.lower())
                self.assertFalse(output.exists())
                self.write_agent_configs()

    def test_rejects_empty_developer_instructions(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        text = contract.read_text(encoding="utf-8")
        contract.write_text(
            text.replace(DEVELOPER_INSTRUCTIONS["runner"], "   "),
            encoding="utf-8",
        )

        result = self.run_role_session()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("developer_instructions", result.stderr.lower())

    def test_rejects_sandbox_policy_override_before_dispatch(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract.write_text(
            contract.read_text(encoding="utf-8").replace(
                'sandbox_mode = "read-only"',
                'sandbox_mode = "workspace-write"',
            ),
            encoding="utf-8",
        )
        output = self.artifact_path("sandbox-override")

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sandbox", result.stderr.lower())
        self.assertFalse(output.exists())

    def test_model_and_effort_overrides_retain_fixed_sandbox(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract.write_text(
            contract.read_text(encoding="utf-8")
            .replace('model = "gpt-5.6-luna"', 'model = "fixture-custom-model"')
            .replace('model_reasoning_effort = "low"', 'model_reasoning_effort = "medium"'),
            encoding="utf-8",
        )
        output = self.artifact_path("custom-model-effort")

        payload = self._role_result(self.run_role_session(output_directory=output))
        captured = json.loads(output.joinpath("captured-invocation.json").read_text(encoding="utf-8"))

        self.assertFalse(payload["result"]["valid"])
        self.assertEqual(captured["model"], "fixture-custom-model")
        self.assertEqual(captured["reasoning_effort"], "medium")
        self.assertEqual(captured["sandbox"], "read-only")

    def test_rejects_malformed_contract_before_dispatch(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract.write_text(
            contract.read_text(encoding="utf-8") + "\ninvalid toml = [\n",
            encoding="utf-8",
        )
        output = self.artifact_path("malformed-contract")

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("malformed", result.stderr.lower())
        self.assertFalse(output.exists())

    def test_rejects_existing_and_workspace_contained_output_before_dispatch(self) -> None:
        existing = self.artifact_path("existing-output")
        existing.mkdir()
        workspace_contained = self.root / "work" / "controller-output"

        for output in (existing, workspace_contained):
            with self.subTest(output=output):
                result = self.run_role_session(output_directory=output)

                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(output.joinpath("captured-invocation.json").exists())

    def test_rejects_artifact_subst_alias_of_workspace_before_dispatch(self) -> None:
        target = self.root / "subst-artifact-parent"
        target.mkdir()
        alias = self._subst_alias_or_skip(target)
        output = alias / "controller-output"

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("workspace", result.stderr.lower())
        self.assertFalse(target.joinpath("controller-output", "captured-invocation.json").exists())

    def test_rejects_session_roots_inside_or_containing_workspace_before_dispatch(self) -> None:
        inside_workspace_home = self.root / "codex-home"
        containing_workspace = self.codex_home / "sessions" / "workspace"
        containing_workspace.mkdir(parents=True)
        shutil.copytree(self.root / ".codex", containing_workspace / ".codex")
        cases = (
            ("inside", inside_workspace_home, self.root),
            ("containing", self.codex_home, containing_workspace),
        )

        for name, codex_home, workspace in cases:
            with self.subTest(name=name):
                output = self.fresh_artifact_path(f"session-boundary-{name}")
                result = self.run_role_session(
                    output_directory=output,
                    environment={"CODEX_HOME": str(codex_home)},
                    workspace=workspace,
                )

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("session root", result.stderr.lower())
                self.assertFalse(output.joinpath("captured-invocation.json").exists())

    def test_rejects_linked_contract_output_schema_and_session_evidence(self) -> None:
        contract = self.root / ".codex" / "agents" / "runner.toml"
        contract_target = self.artifact_path("runner-contract-target.toml")
        contract_target.write_text(contract.read_text(encoding="utf-8"), encoding="utf-8")
        contract.unlink()
        self._symlink_or_skip(contract, contract_target)

        linked_contract = self.run_role_session(output_directory=self.artifact_path("linked-contract"))
        self.assertNotEqual(linked_contract.returncode, 0)
        self.assertIn("reparse", linked_contract.stderr.lower())

    def test_rejects_linked_output_schema_before_dispatch(self) -> None:
        schema_target = self.root / "reviewer-output.schema.json"
        linked_schema = self.root / "linked-reviewer-output.schema.json"
        self._symlink_or_skip(linked_schema, schema_target)
        output = self.artifact_path("linked-schema")

        result = self.run_role_session("reviewer", output_directory=output, output_schema=linked_schema)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reparse", result.stderr.lower())
        self.assertFalse(output.joinpath("captured-invocation.json").exists())

    def test_rejects_linked_session_evidence_before_dispatch(self) -> None:
        session_root = self.codex_home / "sessions"
        session_root.mkdir()
        session_target = self.artifact_path("stale-rollout.jsonl")
        session_target.write_text("{}\n", encoding="utf-8")
        self._symlink_or_skip(session_root / "linked-rollout.jsonl", session_target)
        output = self.artifact_path("linked-session")

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reparse", result.stderr.lower())
        self.assertFalse(output.joinpath("captured-invocation.json").exists())

    def test_rejects_junction_session_root_before_dispatch(self) -> None:
        session_target = self.artifact_path("session-target")
        session_target.mkdir()
        session_root = self.codex_home / "sessions"
        self._directory_link_or_skip(session_root, session_target)
        output = self.artifact_path("junction-session")

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reparse", result.stderr.lower())
        self.assertFalse(output.joinpath("captured-invocation.json").exists())

    def test_rejects_linked_output_root_before_dispatch(self) -> None:
        output_target = self.artifact_path("output-target")
        output_target.mkdir()
        linked_output = self.artifact_path("linked-output")
        self._directory_link_or_skip(linked_output, output_target)

        result = self.run_role_session(output_directory=linked_output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("artifact", result.stderr.lower())
        self.assertFalse(output_target.joinpath("captured-invocation.json").exists())

    def test_rejects_role_path_escape(self) -> None:
        result = self.run_role_session("..\\runner")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("role", result.stderr.lower())

    def test_rejects_wrong_persisted_tuple(self) -> None:
        for name in (
            "PILOT_STUB_MODEL_OVERRIDE",
            "PILOT_STUB_EFFORT_OVERRIDE",
            "PILOT_STUB_SANDBOX_OVERRIDE",
        ):
            with self.subTest(name=name):
                self._assert_invalid({name: "wrong-value"})

    def test_rejects_invalid_json_stdout(self) -> None:
        self._assert_invalid({"PILOT_STUB_INVALID_JSON": "1"})

    def test_rejects_blank_final_response(self) -> None:
        self._assert_invalid({"PILOT_STUB_EMPTY_FINAL": "1"})

    def test_preserves_nonzero_exit_code_and_rejects_result(self) -> None:
        result = self._assert_invalid({"PILOT_STUB_EXIT_CODE": "7"})

        self.assertEqual(result["exit_code"], 7)

    def test_rejects_absent_thread_id(self) -> None:
        self._assert_invalid({"PILOT_STUB_OMIT_THREAD_ID": "1"})

    def test_rejects_missing_rollout(self) -> None:
        self._assert_invalid({"PILOT_STUB_MISSING_ROLLOUT": "1"})

    def test_rejects_rollout_with_matching_id_but_mismatched_session_id(self) -> None:
        result = self._role_result(
            self.run_role_session(
                environment={"PILOT_STUB_SESSION_ID": "wrong-session"}
            )
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertIn(
            "session",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_rejects_rollout_with_out_of_order_timestamps(self) -> None:
        result = self._role_result(
            self.run_role_session(
                environment={"PILOT_STUB_TIMESTAMP_MODE": "backwards"}
            )
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertIn("timestamp", result["failure"].lower())
        self.assertIn(
            "timestamp",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_rejects_rollout_workspace_that_differs_from_requested_workspace(self) -> None:
        other_workspace = self.root.parent / f"{self.root.name}-other-rollout-workspace"
        other_workspace.mkdir()
        self.addCleanup(shutil.rmtree, other_workspace, ignore_errors=True)

        result = self._role_result(
            self.run_role_session(
                environment={"PILOT_STUB_ROLLOUT_CWD": str(other_workspace)}
            )
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertIn(
            "workspace",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_rejects_completion_before_context_even_with_tied_timestamps(self) -> None:
        result = self._role_result(
            self.run_role_session(
                environment={"PILOT_STUB_ROLLOUT_COMPLETION_BEFORE_CONTEXT": "1"}
            )
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertIn(
            "ordered",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_rejects_numeric_event_and_rollout_thread_ids(self) -> None:
        cases = (
            (
                "event",
                {
                    "PILOT_STUB_THREAD_ID": "42",
                    "PILOT_STUB_NUMERIC_EVENT_THREAD_ID": "1",
                },
            ),
            (
                "rollout",
                {
                    "PILOT_STUB_THREAD_ID": "43",
                    "PILOT_STUB_NUMERIC_ROLLOUT_THREAD_ID": "1",
                },
            ),
        )
        for name, environment in cases:
            with self.subTest(name=name):
                result = self._role_result(
                    self.run_role_session(environment=environment)
                )["result"]

                self.assertFalse(result["valid"])
                self.assertEqual(result["source_rollout"], "")
                self.assertIn(
                    "thread",
                    Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
                )

    def test_rejects_ambiguous_fresh_matching_rollouts(self) -> None:
        result = self._role_result(
            self.run_role_session(
                environment={"PILOT_STUB_DUPLICATE_MATCHING_ROLLOUT": "1"}
            )
        )["result"]

        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertIn(
            "ambiguous",
            Path(result["diagnostics"]).read_text(encoding="utf-8-sig").lower(),
        )

    def test_ignores_stale_matching_and_fresh_unrelated_rollouts(self) -> None:
        thread_id = "00000000-0000-0000-0000-000000000123"
        stale_dir = self.codex_home / "sessions" / "2025" / "01" / "01"
        stale_dir.mkdir(parents=True)
        records = (
            {"timestamp": "2025-01-01T00:00:00Z", "type": "session_meta", "payload": {"id": thread_id}},
            {
                "timestamp": "2025-01-01T00:00:00Z",
                "type": "turn_context",
                "payload": {
                    "model": "gpt-5.6-luna",
                    "effort": "low",
                    "sandbox_policy": {"type": "read-only"},
                },
            },
            {
                "timestamp": "2025-01-01T00:00:00Z",
                "type": "event_msg",
                "payload": {"type": "task_complete"},
            },
        )
        stale_dir.joinpath("rollout-stale.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )

        result = self._role_result(
            self.run_role_session(
                environment={
                    "PILOT_STUB_THREAD_ID": thread_id,
                    "PILOT_STUB_MISSING_ROLLOUT": "1",
                    "PILOT_STUB_UNRELATED_ROLLOUT": "1",
                }
            )
        )["result"]

        self.assertEqual(result["thread_id"], thread_id)
        self.assertFalse(result["valid"])
        self.assertEqual(result["source_rollout"], "")
        self.assertEqual(len(tuple(self.codex_home.joinpath("sessions").rglob("*.jsonl"))), 2)

    def test_rejects_incomplete_completion(self) -> None:
        result = self._assert_invalid({"PILOT_STUB_INCOMPLETE_COMPLETION": "1"})

        self.assertNotEqual(result["completion"], "task_complete")

    def test_rejects_output_path_with_parent_traversal(self) -> None:
        output = self.artifact_path("owned", "..", "escaped")

        result = self.run_role_session(output_directory=output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("output", result.stderr.lower())
