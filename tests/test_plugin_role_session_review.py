from __future__ import annotations

import os
import json
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.plugin_role_session_test_support import PythonSessionTestCase


class SessionReviewDefectTests(PythonSessionTestCase):
    def test_reused_output_cannot_reuse_stale_final_from_prior_success(self) -> None:
        # Given: one successful invocation has populated the owned output directory.
        from orchestration_session import SessionOutcome

        output = self.root / "work" / "reused-output"
        request = self.session_request(output)
        with patch.dict(os.environ, self.session_environment({}), clear=False):
            first = self.invoke(request)
        self.assertEqual(first.outcome, SessionOutcome.SUCCESS)
        self.assertTrue(output.joinpath("final.txt").is_file())

        # When: the next dispatch reuses the directory but emits no current final.
        environment = self.session_environment({"PILOT_STUB_OMIT_FINAL": "1"})
        with patch.dict(os.environ, environment, clear=False):
            second = self.invoke(request)

        # Then: the stale prior final cannot establish current success.
        self.assertEqual(second.outcome, SessionOutcome.FINAL_INVALID)
        self.assertFalse(second.valid)
        self.assertFalse(Path(second.evidence.final).is_file())

    def test_fresh_matching_plus_fresh_unrelated_rollout_is_ambiguous(self) -> None:
        # Given: the stub will emit one matching and one unrelated fresh rollout.
        from orchestration_session import SessionOutcome

        request = self.session_request(self.root / "work" / "fresh-unrelated")
        environment = self.session_environment({"PILOT_STUB_UNRELATED_ROLLOUT": "1"})

        # When: both files appear during one current dispatch.
        with patch.dict(os.environ, environment, clear=False):
            result = self.invoke(request)

        # Then: unrelated current evidence makes the dispatch ambiguous.
        self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)
        self.assertFalse(result.valid)
        self.assertIsNone(result.evidence.source_rollout)

    def test_malformed_session_meta_payloads_return_typed_rollout_failure(self) -> None:
        # Given: structurally invalid nested session_meta payload variants.
        from orchestration_session import SessionOutcome

        for mode in ("list", "missing", "string"):
            with self.subTest(mode=mode):
                request = self.session_request(self.root / "work" / f"meta-{mode}")
                environment = self.session_environment({"PILOT_STUB_META_PAYLOAD_MODE": mode})

                # When: malformed nested rollout JSON crosses the parser boundary.
                with patch.dict(os.environ, environment, clear=False):
                    result = self.invoke(request)

                # Then: no raw mapping/type exception escapes the public API.
                self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)
                self.assertFalse(result.valid)

    def test_wrong_nested_rollout_types_never_escape_as_raw_type_errors(self) -> None:
        # Given: malformed IDs, context, sandbox, and terminal payload shapes.
        from orchestration_session import SessionOutcome

        cases = (
            {"PILOT_STUB_META_ID_MODE": "list"},
            {"PILOT_STUB_CONTEXT_PAYLOAD_MODE": "list"},
            {"PILOT_STUB_SANDBOX_POLICY_MODE": "list"},
            {"PILOT_STUB_TERMINAL_PAYLOAD_MODE": "list"},
        )
        for index, fault in enumerate(cases):
            with self.subTest(fault=fault):
                request = self.session_request(self.root / "work" / f"nested-{index}")
                with patch.dict(os.environ, self.session_environment(fault), clear=False):
                    result = self.invoke(request)
                self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)

    def test_duplicate_or_conflicting_context_and_terminal_records_are_rejected(self) -> None:
        # Given: ambiguous context and terminal sequences that formerly selected first/last.
        from orchestration_session import SessionOutcome

        cases = (
            {"PILOT_STUB_CONTEXT_MODE": "duplicate"},
            {"PILOT_STUB_CONTEXT_MODE": "conflicting"},
            {"PILOT_STUB_TERMINAL_MODE": "duplicate"},
            {"PILOT_STUB_TERMINAL_MODE": "aborted_then_complete"},
        )
        for index, fault in enumerate(cases):
            with self.subTest(fault=fault):
                request = self.session_request(self.root / "work" / f"ambiguous-{index}")

                # When: the ambiguous rollout is parsed.
                with patch.dict(os.environ, self.session_environment(fault), clear=False):
                    result = self.invoke(request)

                # Then: no first/last-record heuristic can establish success.
                self.assertEqual(result.outcome, SessionOutcome.ROLLOUT_INVALID)
                self.assertFalse(result.valid)

    def test_timeout_kills_hanging_child_and_grandchild_process_tree(self) -> None:
        # Given: a typed sub-two-second timeout and a stub that leaves a grandchild alive.
        from orchestration_session import SessionOutcome

        output = self.root / "work" / "timeout-tree"
        request = replace(self.session_request(output), timeout_seconds=0.5)
        environment = self.session_environment(
            {
                "PILOT_STUB_HANG_WITH_GRANDCHILD": "1",
                "PILOT_STUB_HANG_SECONDS": "2",
            }
        )

        # When: the child exceeds its caller-selected timeout.
        started = time.monotonic()
        with patch.dict(os.environ, environment, clear=False):
            result = self.invoke(request)
        elapsed = time.monotonic() - started

        # Then: timeout is typed and the complete process tree is gone and reaped.
        self.assertEqual(result.outcome, SessionOutcome.PROCESS_TIMEOUT)
        self.assertFalse(result.valid)
        self.assertLess(elapsed, 2.0)
        pids = json.loads(output.joinpath("hanging-pids.json").read_text(encoding="utf-8"))
        self.assertFalse(self._process_exists(pids["child"]))
        self.assertFalse(self._process_exists(pids["grandchild"]))

    def test_timeout_must_be_positive_when_explicit(self) -> None:
        # Given: the frozen request's optional timeout boundary.
        from orchestration_session import SessionRequest, SessionRequestError

        # When/Then: None remains unbounded while nonpositive values are rejected.
        base = self.session_request(self.root / "work" / "none")
        unbounded = SessionRequest(
            workspace=base.workspace,
            output_directory=base.output_directory,
            role=base.role,
            stage=base.stage,
            task=base.task,
            context=base.context,
            codex_executable=base.codex_executable,
        )
        self.assertIsNone(unbounded.timeout_seconds)
        for value in (0.0, -1.0, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(SessionRequestError):
                replace(base, timeout_seconds=value)

    @staticmethod
    def _process_exists(pid: int) -> bool:
        if os.name == "nt":
            result = subprocess.run(
                ("tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"),
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            return f'"{pid}"' in result.stdout
        stat = Path(f"/proc/{pid}/stat")
        if stat.is_file():
            fields = stat.read_text(encoding="utf-8").split()
            return len(fields) > 2 and fields[2] != "Z"
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
