from __future__ import annotations

import json
from pathlib import Path

from tests.plugin_runtime_test_support import PluginRuntimeTestCase


class PluginRuntimeCompatibilityTests(PluginRuntimeTestCase):
    def test_accepts_terminal_without_thread_id_when_rollout_binds_started_thread(self) -> None:
        summary = self.assert_success_summary(
            self.run_runtime(
                "runner",
                output_name="terminal-without-thread-id",
                environment={"PLUGIN_STUB_OMIT_COMPLETED_THREAD_ID": "1"},
            )
        )

        events = [
            json.loads(line)
            for line in Path(summary["events"]).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        dispatch = json.loads(Path(summary["dispatches"]).read_text(encoding="utf-8"))

        self.assertEqual(events[-1]["type"], "turn.completed")
        self.assertNotIn("thread_id", events[-1])
        self.assertEqual(dispatch["thread_id"], events[0]["thread_id"])
        self.assertTrue(Path(dispatch["source_rollout"]).is_file())

    def test_rejects_terminal_without_thread_id_when_no_rollout_binds_started_thread(self) -> None:
        summary = self.assert_failed_summary(
            self.run_runtime(
                "runner",
                output_name="terminal-without-thread-id-no-rollout",
                environment={
                    "PLUGIN_STUB_OMIT_COMPLETED_THREAD_ID": "1",
                    "PLUGIN_STUB_MISSING_ROLLOUT": "1",
                },
            )
        )

        self.assertIn("rollout", summary["failure"].lower())

    def test_rejects_blank_or_nonstring_present_terminal_thread_id(self) -> None:
        source = """
import json
import sys
sys.path.insert(0, sys.argv[1])
import _runtime_evidence as evidence
from _runtime_paths import RuntimeContractError
started = {"type": "thread.started", "thread_id": "thread"}
terminals = (
    {"type": "turn.completed", "thread_id": ""},
    {"type": "turn.completed", "thread_id": 7},
)
rejected = 0
for terminal in terminals:
    stdout = "\\n".join(json.dumps(event) for event in (started, terminal))
    try:
        evidence.parse_event_stream(stdout)
    except RuntimeContractError:
        rejected += 1
print(json.dumps({"rejected": rejected}))
"""
        process = self.run_runtime_module(source)

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(json.loads(process.stdout)["rejected"], 2)

    def test_ignores_locked_unrelated_fresh_rollout(self) -> None:
        result = self._run_rollout_reader_fault("unrelated")

        self.assertTrue(result["success"])
        self.assertEqual(result["model"], "gpt-5.6-luna")

    def test_ignores_reparse_invalid_unrelated_fresh_rollout(self) -> None:
        result = self._run_rollout_reader_fault("reparse")

        self.assertTrue(result["success"])
        self.assertEqual(result["model"], "gpt-5.6-luna")

    def test_rejects_locked_target_rollout(self) -> None:
        result = self._run_rollout_reader_fault("target")

        self.assertFalse(result["success"])
        self.assertIn("locked rollout", result["failure"])

    def test_rejects_duplicate_matching_fresh_rollouts(self) -> None:
        result = self._run_rollout_reader_fault("duplicate")

        self.assertFalse(result["success"])
        self.assertIn("exactly one", result["failure"])

    def _run_rollout_reader_fault(self, scenario: str) -> dict[str, bool | str]:
        session_root = self.codex_home / "sessions"
        thread_id = "00000000-0000-0000-0000-000000000777"
        source = f"""
import json
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _runtime_evidence as evidence
import _runtime_rollout_reader as reader
from _runtime_paths import RuntimeContractError
session_root = Path({str(session_root)!r})
workspace = Path({str(self.workspace)!r})
thread_id = {thread_id!r}
directory = session_root / "2026" / "07" / "13"
directory.mkdir(parents=True)
timestamp = "2026-07-13T00:00:00Z"
def records(identifier):
    return (
        {{"timestamp": timestamp, "type": "session_meta", "payload": {{"id": identifier, "session_id": identifier, "timestamp": timestamp, "cwd": str(workspace), "is_ephemeral": False}}}},
        {{"timestamp": timestamp, "type": "turn_context", "payload": {{"model": "gpt-5.6-luna", "effort": "low", "sandbox_policy": {{"type": "read-only"}}}}}},
        {{"timestamp": timestamp, "type": "event_msg", "payload": {{"type": "task_complete"}}}},
    )
def write(path, identifier):
    path.write_text("".join(json.dumps(record) + "\\n" for record in records(identifier)), encoding="utf-8")
unrelated = directory / "a-unrelated.jsonl"
target = directory / f"z-{{thread_id}}.jsonl"
write(unrelated, "00000000-0000-0000-0000-000000000888")
write(target, thread_id)
scenario = {scenario!r}
if scenario == "duplicate":
    write(directory / f"y-duplicate-{{thread_id}}.jsonl", thread_id)
original = evidence.read_rollout_records
def read(path, root):
    if (scenario == "unrelated" and path == unrelated) or (scenario == "target" and path == target):
        raise RuntimeContractError("fixture simulates a concurrent locked rollout")
    return original(path, root)
evidence.read_rollout_records = read
if scenario == "reparse":
    original_safe = reader._safe_session_file
    def safe(path, root):
        if path == unrelated:
            raise RuntimeContractError("fixture simulates an unrelated reparse point")
        return original_safe(path, root)
    reader._safe_session_file = safe
try:
    result = evidence.find_fresh_rollout(session_root, frozenset(), thread_id, workspace)
except RuntimeContractError as error:
    print(json.dumps({{"success": False, "failure": str(error)}}))
else:
    print(json.dumps({{"success": True, "model": result.model}}))
"""
        process = self.run_runtime_module(source)

        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return json.loads(process.stdout)
