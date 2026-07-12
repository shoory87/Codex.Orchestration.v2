from __future__ import annotations

import json
import os
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

from tests.plugin_role_session_test_support import (  # noqa: E402
    CODEX_STUB, PythonSessionTestCase, RoleName,
    SESSION_MODULE, load_role_catalog,
)


class PythonSessionApiContractTests(PythonSessionTestCase):
    def test_wished_for_invoke_role_session_api_exists(self) -> None:
        # Given: the canonical packaged scripts directory.
        scripts = SESSION_MODULE.parent

        # When/Then: the session module exposes the single-request API.
        self.assertTrue(SESSION_MODULE.is_file(), "orchestration_session.py must be packaged")
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from orchestration_session import invoke_role_session

        self.assertTrue(callable(invoke_role_session))

    def test_session_types_are_frozen_and_branded(self) -> None:
        # Given: the wished-for typed session boundary.
        scripts = SESSION_MODULE.parent
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))

        # When/Then: callers can construct one immutable request from branded paths/text.
        from orchestration_session import (
            CodexExecutable,
            OutputDirectory,
            SessionRequest,
            StageContext,
            StageName,
            TaskText,
            WorkspacePath,
        )

        request = SessionRequest(
            workspace=WorkspacePath(self.root),
            output_directory=OutputDirectory(self.root / "work" / "typed"),
            role=load_role_catalog(self.root).get(RoleName.RUNNER),
            stage=StageName("research"),
            task=TaskText("inspect"),
            context=StageContext("none"),
            codex_executable=CodexExecutable(command="codex", prefix=()),
        )
        with self.assertRaises(FrozenInstanceError):
            request.task = TaskText("mutated")

    def test_invokes_stub_with_utf8_stdin_and_returns_verified_evidence(self) -> None:
        # Given: a typed runner request with multiline Korean and shell metacharacters.
        from orchestration_session import (
            CodexExecutable,
            OutputDirectory,
            SessionOutcome,
            SessionRequest,
            StageContext,
            StageName,
            TaskText,
            WorkspacePath,
            invoke_role_session,
        )

        output = self.root / "external-output"
        task = "한글 첫 줄\n$HOME; $(touch forbidden) & | < > `literal`\n끝"
        request = SessionRequest(
            workspace=WorkspacePath(self.root),
            output_directory=OutputDirectory(output),
            role=load_role_catalog(self.root).get(RoleName.RUNNER),
            stage=StageName("research"),
            task=TaskText(task),
            context=StageContext("P1 runner_brief only"),
            codex_executable=CodexExecutable(
                command=sys.executable,
                prefix=(str(CODEX_STUB),),
            ),
            timeout_seconds=30.0,
        )
        environment = {
            "PATH": str(self.bin_dir) + os.pathsep + os.environ["PATH"],
            "CODEX_HOME": str(self.codex_home),
            "CODEX_INTERNAL_ORIGINATOR_OVERRIDE": "parent-origin",
            "CODEX_THREAD_ID": "parent-thread",
            "CODEX_PERMISSION_PROFILE": "parent-profile",
        }

        # When: the canonical API invokes the real executable stub.
        with patch.dict(os.environ, environment, clear=False):
            result = invoke_role_session(request)
            self.assertEqual(os.environ["CODEX_THREAD_ID"], "parent-thread")

        # Then: subprocess and persisted rollout agree on a successful tuple.
        self.assertEqual(result.outcome, SessionOutcome.SUCCESS)
        self.assertTrue(result.valid)
        self.assertEqual(
            (
                result.evidence.model,
                result.evidence.reasoning_effort,
                result.evidence.sandbox,
                result.evidence.completion,
            ),
            ("gpt-5.6-luna", "low", "read-only", "task_complete"),
        )
        prompt = output.joinpath("captured-prompt.txt").read_text(encoding="utf-8")
        self.assertEqual(prompt.split("Stage task:\n", 1)[1].split("\n\nStage context:", 1)[0], task)
        captured = json.loads(output.joinpath("captured-environment.json").read_text(encoding="utf-8"))
        self.assertEqual(set(captured.values()), {False})
        self.assertEqual(Path(result.evidence.source_rollout).stem, f"rollout-{result.evidence.thread_id}")

    def test_returns_stable_typed_failures_for_child_stdout_final_and_rollout_faults(self) -> None:
        # Given: independent faults that exit/final prose alone must not bless.
        from orchestration_session import SessionOutcome

        cases = (
            ({"PILOT_STUB_EXIT_CODE": "7"}, SessionOutcome.CHILD_FAILED),
            ({"PILOT_STUB_INVALID_JSON": "1"}, SessionOutcome.STDOUT_INVALID),
            ({"PILOT_STUB_OMIT_THREAD_ID": "1"}, SessionOutcome.STDOUT_INVALID),
            ({"PILOT_STUB_EMPTY_FINAL": "1"}, SessionOutcome.FINAL_INVALID),
            ({"PILOT_STUB_INVALID_UTF8_FINAL": "1"}, SessionOutcome.FINAL_INVALID),
            ({"PILOT_STUB_MISSING_ROLLOUT": "1"}, SessionOutcome.ROLLOUT_INVALID),
            ({"PILOT_STUB_INCOMPLETE_COMPLETION": "1"}, SessionOutcome.ROLLOUT_INVALID),
            ({"PILOT_STUB_MODEL_OVERRIDE": "wrong"}, SessionOutcome.ROLLOUT_INVALID),
            ({"PILOT_STUB_TIMESTAMP_MODE": "backwards"}, SessionOutcome.ROLLOUT_INVALID),
        )
        for index, (fault, expected) in enumerate(cases):
            with self.subTest(fault=fault):
                request = self.session_request(self.root / "work" / f"fault-{index}")
                environment = self.session_environment(fault)

                # When: one faulty executable session is invoked.
                with patch.dict(os.environ, environment, clear=False):
                    result = self.invoke(request)

                # Then: the result is typed, invalid, and retains artifact paths.
                self.assertEqual(result.outcome, expected)
                self.assertFalse(result.valid)
                self.assertTrue(Path(result.evidence.events).is_file())
                self.assertTrue(Path(result.evidence.diagnostics).is_file())

    def test_accepts_only_new_bytes_appended_to_an_existing_rollout(self) -> None:
        # Given: a stale file snapshot that the stub will append a complete current rollout to.
        thread_id = "00000000-0000-0000-0000-000000000321"
        rollout = self.codex_home / "sessions" / "2026" / "07" / "11" / f"rollout-{thread_id}.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text('{"type":"stale-record"}\n', encoding="utf-8")
        request = self.session_request(self.root / "work" / "appended")
        environment = self.session_environment(
            {
                "PILOT_STUB_THREAD_ID": thread_id,
                "PILOT_STUB_APPEND_ROLLOUT": "1",
            }
        )

        # When: the executable appends rather than creates its rollout.
        with patch.dict(os.environ, environment, clear=False):
            result = self.invoke(request)

        # Then: only appended bytes are parsed and bind successfully.
        from orchestration_session import SessionOutcome

        self.assertEqual(result.outcome, SessionOutcome.SUCCESS)
        self.assertEqual(result.evidence.thread_id, thread_id)

    def test_rejects_adversarial_fresh_and_appended_rollout_state(self) -> None:
        # Given: stale/fresh/duplicate/malformed evidence attacks.
        cases = (
            {"PILOT_STUB_MISSING_ROLLOUT": "1", "PILOT_STUB_UNRELATED_ROLLOUT": "1"},
            {"PILOT_STUB_DUPLICATE_ROLLOUT": "1"},
            {"PILOT_STUB_MALFORMED_APPENDED_ROLLOUT": "1"},
            {"PILOT_STUB_ROLLOUT_JSON_ARRAY": "1"},
            {"PILOT_STUB_DUPLICATE_META": "1"},
            {"PILOT_STUB_CONFLICTING_META_THREAD": "1"},
            {"PILOT_STUB_EPHEMERAL_ROLLOUT": "1"},
        )
        from orchestration_session import SessionOutcome

        for index, fault in enumerate(cases):
            with self.subTest(fault=fault):
                with patch.dict(os.environ, self.session_environment(fault), clear=False):
                    result = self.invoke(self.session_request(self.root / "work" / f"state-{index}"))

                # Then: no stale or ambiguous evidence can yield success.
                self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)
                self.assertFalse(result.valid)

    def test_stale_matching_plus_fresh_unrelated_cannot_bind(self) -> None:
        # Given: a valid-looking stale match and only an unrelated fresh rollout.
        from orchestration_session import SessionOutcome

        thread_id = "00000000-0000-0000-0000-000000000654"
        stale = self.codex_home / "sessions" / "2025" / "01" / "01" / "stale.jsonl"
        stale.parent.mkdir(parents=True)
        stale.write_text(
            "\n".join(
                json.dumps(record)
                for record in (
                    {"timestamp": "2025-01-01T00:00:00Z", "type": "session_meta", "payload": {"id": thread_id}},
                    {"timestamp": "2025-01-01T00:00:00Z", "type": "turn_context", "payload": {"model": "gpt-5.6-luna", "effort": "low", "sandbox_policy": {"type": "read-only"}}},
                    {"timestamp": "2025-01-01T00:00:01Z", "type": "event_msg", "payload": {"type": "task_complete"}},
                )
            ) + "\n",
            encoding="utf-8",
        )
        environment = self.session_environment(
            {
                "PILOT_STUB_THREAD_ID": thread_id,
                "PILOT_STUB_MISSING_ROLLOUT": "1",
                "PILOT_STUB_UNRELATED_ROLLOUT": "1",
            }
        )

        # When: the current dispatch emits no fresh matching rollout.
        with patch.dict(os.environ, environment, clear=False):
            result = self.invoke(self.session_request(self.root / "work" / "stale"))

        # Then: stale bytes never satisfy current evidence.
        self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)
        self.assertIsNone(result.evidence.source_rollout)

    def test_argv_is_exact_and_optional_schema_is_resolved(self) -> None:
        # Given: a request with an output schema.
        from orchestration_session import SchemaPath, SessionRequest

        output = self.root / "work" / "argv"
        schema = self.root / "schema.json"
        schema.write_text("{}\n", encoding="utf-8")
        base = self.session_request(output)
        request = SessionRequest(
            workspace=base.workspace,
            output_directory=base.output_directory,
            role=base.role,
            stage=base.stage,
            task=base.task,
            context=base.context,
            codex_executable=base.codex_executable,
            output_schema=SchemaPath(schema),
            timeout_seconds=base.timeout_seconds,
        )

        # When: the role session invokes the executable stub.
        with patch.dict(os.environ, self.session_environment({}), clear=False):
            result = self.invoke(request)

        # Then: the captured argv is the complete strict non-shell contract.
        captured = json.loads(output.joinpath("captured-arguments.json").read_text(encoding="utf-8"))
        self.assertEqual(
            captured["argv"],
            [
                "exec",
                "--cd",
                str(self.root.resolve()),
                "--skip-git-repo-check",
                "--json",
                "--strict-config",
                "--color",
                "never",
                "--model",
                "gpt-5.6-luna",
                "--sandbox",
                "read-only",
                "-c",
                'model_reasoning_effort="low"',
                "--output-schema",
                str(schema.resolve()),
                "--output-last-message",
                str(output.resolve() / "final.txt"),
                "-",
            ],
        )
        self.assertEqual(result.evidence.output_schema, schema.resolve())

    def test_rejects_duplicate_or_conflicting_stdout_threads(self) -> None:
        # Given: stdout with more than one thread identity.
        from orchestration_session import SessionOutcome

        for fault in ("PILOT_STUB_DUPLICATE_THREAD_STDOUT", "PILOT_STUB_CONFLICTING_THREAD_STDOUT"):
            with self.subTest(fault=fault):
                with patch.dict(os.environ, self.session_environment({fault: "1"}), clear=False):
                    result = self.invoke(self.session_request(self.root / "work" / fault))

                # Then: ambiguity fails before rollout prose can be trusted.
                self.assertEqual(result.outcome, SessionOutcome.STDOUT_INVALID)

    def test_rejects_rollout_that_overlaps_prior_session_completion(self) -> None:
        # Given: a prior completion later than this deterministic stub rollout starts.
        from orchestration_session import SessionOutcome, SessionRequest, TimestampText

        base = self.session_request(self.root / "work" / "overlap")
        request = SessionRequest(
            workspace=base.workspace,
            output_directory=base.output_directory,
            role=base.role,
            stage=base.stage,
            task=base.task,
            context=base.context,
            codex_executable=base.codex_executable,
            previous_completed_at=TimestampText("2100-01-01T00:00:00Z"),
            timeout_seconds=base.timeout_seconds,
        )

        # When: the current rollout starts before that boundary.
        with patch.dict(os.environ, self.session_environment({}), clear=False):
            result = self.invoke(request)

        # Then: sequential timestamp evidence fails closed.
        self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)
