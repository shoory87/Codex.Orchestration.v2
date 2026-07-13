from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "scripts" / "CodexOrchestration.Common.ps1"
MAX_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_RECORDS = 4096
WORKSPACE_PLACEHOLDER = "__WRAPPER_WORKSPACE__"


def complete_rollout(thread_id: str = "thread") -> list[dict[str, object]]:
    return [
        {
            "timestamp": "2026-07-13T00:00:00Z",
            "type": "session_meta",
            "payload": {
                "id": thread_id,
                "session_id": thread_id,
                "timestamp": "2026-07-13T00:00:00Z",
                "cwd": WORKSPACE_PLACEHOLDER,
                "is_ephemeral": False,
            },
        },
        {
            "timestamp": "2026-07-13T00:00:01Z",
            "type": "turn_context",
            "payload": {
                "model": "fixture-model",
                "effort": "medium",
                "sandbox_policy": {"type": "read-only"},
            },
        },
        {
            "timestamp": "2026-07-13T00:00:02Z",
            "type": "event_msg",
            "payload": {"type": "task_complete"},
        },
    ]


class WrapperPersistedRolloutReaderTests(unittest.TestCase):
    def _read_rollout(
        self,
        payload: bytes,
        *,
        swap_payload: bytes | None = None,
        replace_file: bool = False,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, object] | None]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = root / "workspace"
            session_root = root / "controller-sessions"
            rollout = session_root / "2026" / "07" / "13" / "rollout-thread.jsonl"
            workspace.mkdir()
            encoded_workspace = json.dumps(str(workspace), separators=(",", ":")).encode("utf-8")
            placeholder = json.dumps(WORKSPACE_PLACEHOLDER).encode("utf-8")
            payload = payload.replace(placeholder, encoded_workspace)
            if swap_payload is not None:
                swap_payload = swap_payload.replace(placeholder, encoded_workspace)
            rollout.parent.mkdir(parents=True)
            rollout.write_bytes(payload)
            diagnostics = root / "diagnostics.log"
            diagnostics.touch()
            environment = os.environ | {
                "WRAPPER_COMMON": str(COMMON),
                "WRAPPER_WORKSPACE": str(workspace),
                "WRAPPER_SESSION_ROOT": str(session_root),
                "WRAPPER_ROLLOUT": str(rollout),
                "WRAPPER_DIAGNOSTICS": str(diagnostics),
                "WRAPPER_SWAP": "1" if swap_payload is not None else "",
                "WRAPPER_SWAP_CONTENT": (swap_payload or b"").decode("utf-8"),
                "WRAPPER_SWAP_REPLACES_FILE": "1" if replace_file else "",
            }
            script = r'''
$ErrorActionPreference = 'Stop'
. $env:WRAPPER_COMMON
if ($env:WRAPPER_SWAP -eq '1') {
    $global:OriginalCodexLockedFileOpen = (Get-Command Open-CodexLockedFile -CommandType Function).ScriptBlock
    $global:CodexLockedFileOpenCount = 0
    function Open-CodexLockedFile {
        param([Parameter(Mandatory = $true)][string]$Path)
        $global:CodexLockedFileOpenCount++
        if ($global:CodexLockedFileOpenCount -eq 2) {
            if ($env:WRAPPER_SWAP_REPLACES_FILE -eq '1') {
                $ReplacementPath = "$Path.replacement"
                [System.IO.File]::WriteAllText(
                    $ReplacementPath,
                    $env:WRAPPER_SWAP_CONTENT,
                    (New-Object System.Text.UTF8Encoding($false))
                )
                [System.IO.File]::Replace($ReplacementPath, $Path, "$Path.backup")
            }
            else {
                [System.IO.File]::WriteAllText(
                    $Path,
                    $env:WRAPPER_SWAP_CONTENT,
                    (New-Object System.Text.UTF8Encoding($false))
                )
            }
        }
        return & $global:OriginalCodexLockedFileOpen -Path $Path
    }
}
$Result = Get-CodexPersistedRollout `
    -Workspace $env:WRAPPER_WORKSPACE `
    -SessionRoot $env:WRAPPER_SESSION_ROOT `
    -FilesBefore @{} `
    -ThreadId 'thread' `
    -DiagnosticsPath $env:WRAPPER_DIAGNOSTICS
[pscustomobject]@{
    found = $null -ne $Result
    model = if ($null -eq $Result) { '' } else { [string]$Result.model }
    diagnostics = [System.IO.File]::ReadAllText($env:WRAPPER_DIAGNOSTICS)
} | ConvertTo-Json -Compress
'''
            result = subprocess.run(
                ("powershell", "-NoProfile", "-Command", script),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
            )
            value = json.loads(result.stdout) if result.returncode == 0 else None
            return result, value

    def _payload(self, records: list[dict[str, object]]) -> bytes:
        return b"".join(
            json.dumps(record, separators=(",", ":")).encode("utf-8") + b"\n"
            for record in records
        )

    def test_accepts_a_bounded_valid_rollout(self) -> None:
        result, value = self._read_rollout(self._payload(complete_rollout()))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(value, {"found": True, "model": "fixture-model", "diagnostics": ""})

    def test_accepts_a_bounded_valid_rollout_with_offset_timestamps(self) -> None:
        rollout = complete_rollout()
        rollout[0]["timestamp"] = "2026-07-13T00:00:00+09:00"
        rollout[0]["payload"] = {
            "id": "thread",
            "session_id": "thread",
            "timestamp": "2026-07-13T00:00:00+09:00",
            "cwd": WORKSPACE_PLACEHOLDER,
            "is_ephemeral": False,
        }
        rollout[1]["timestamp"] = "2026-07-13T00:00:01+09:00"
        rollout[2]["timestamp"] = "2026-07-13T00:00:02+09:00"

        result, value = self._read_rollout(self._payload(rollout))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(value, {"found": True, "model": "fixture-model", "diagnostics": ""})

    def test_rejects_malformed_and_limit_exceeding_rollouts_before_acceptance(self) -> None:
        oversized_line = self._payload(complete_rollout()[:2]) + (
            b'{"timestamp":"2026-07-13T00:00:02Z","type":"event_msg","payload":{"type":"note","text":"'
            + b"x" * (MAX_LINE_BYTES + 1)
            + b'"}}\n'
        )
        too_many_records = self._payload(complete_rollout()[:2]) + b"".join(
            b'{"timestamp":"2026-07-13T00:00:02Z","type":"event_msg","payload":{"type":"note"}}\n'
            for _ in range(MAX_RECORDS - 1)
        ) + self._payload(complete_rollout()[2:])
        below_line_above_total = self._payload(complete_rollout()[:2]) + b"".join(
            b'{"timestamp":"2026-07-13T00:00:02Z","type":"event_msg","payload":{"type":"note","text":"'
            + b"x" * (MAX_LINE_BYTES // 2)
            + b'"}}\n'
            for _ in range(17)
        ) + self._payload(complete_rollout()[2:])
        cases = {
            "malformed": self._payload(complete_rollout()) + b"not-json\n",
            "oversized-line": oversized_line,
            "excessive-records": too_many_records,
            "oversized-total": below_line_above_total,
        }
        self.assertGreater(len(below_line_above_total), MAX_BYTES)

        for name, payload in cases.items():
            with self.subTest(name=name):
                result, value = self._read_rollout(payload)

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(value["found"], False)
                self.assertIn("rollout", str(value["diagnostics"]).lower())

    def test_rejects_non_object_non_string_type_and_malformed_unrelated_event_records(self) -> None:
        numeric_type = {
            "timestamp": "2026-07-13T00:00:03Z",
            "type": 7,
            "payload": {"type": "note"},
        }
        malformed_event_message = {
            "timestamp": "2026-07-13T00:00:03Z",
            "type": "event_msg",
            "payload": [],
        }
        cases = {
            "array-record": self._payload(complete_rollout()) + b"[]\n",
            "numeric-type": self._payload(complete_rollout())
            + json.dumps(numeric_type).encode("utf-8")
            + b"\n",
            "unrelated-event-message-with-array-payload": self._payload(complete_rollout())
            + json.dumps(malformed_event_message).encode("utf-8")
            + b"\n",
        }

        for name, payload in cases.items():
            with self.subTest(name=name):
                result, value = self._read_rollout(payload)

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(value["found"], False)
                self.assertIn("rollout", str(value["diagnostics"]).lower())

    def test_rejects_timezone_less_metadata_context_and_completion_timestamps(self) -> None:
        timezone_less = "2026-07-13T00:00:00"
        metadata_record = complete_rollout()
        metadata_record[0]["timestamp"] = timezone_less
        metadata_payload = complete_rollout()
        metadata_payload[0]["payload"] = {
            "id": "thread",
            "session_id": "thread",
            "timestamp": timezone_less,
            "cwd": WORKSPACE_PLACEHOLDER,
            "is_ephemeral": False,
        }
        context = complete_rollout()
        context[1]["timestamp"] = timezone_less
        completion = complete_rollout()
        completion[2]["timestamp"] = timezone_less
        cases = {
            "metadata-record": metadata_record,
            "metadata-payload": metadata_payload,
            "context": context,
            "completion": completion,
        }

        for name, records in cases.items():
            with self.subTest(name=name):
                result, value = self._read_rollout(self._payload(records))

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(value["found"], False)
                self.assertIn("rollout", str(value["diagnostics"]).lower())

    def test_rejects_leading_whitespace_in_metadata_context_and_completion_timestamps(self) -> None:
        leading_whitespace = " 2026-07-13T00:00:00Z"
        metadata_record = complete_rollout()
        metadata_record[0]["timestamp"] = leading_whitespace
        metadata_payload = complete_rollout()
        metadata_payload[0]["payload"] = {
            "id": "thread",
            "session_id": "thread",
            "timestamp": leading_whitespace,
            "cwd": WORKSPACE_PLACEHOLDER,
            "is_ephemeral": False,
        }
        context = complete_rollout()
        context[1]["timestamp"] = leading_whitespace
        completion = complete_rollout()
        completion[2]["timestamp"] = leading_whitespace
        cases = {
            "metadata-record": metadata_record,
            "metadata-payload": metadata_payload,
            "context": context,
            "completion": completion,
        }

        for name, records in cases.items():
            with self.subTest(name=name):
                result, value = self._read_rollout(self._payload(records))

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(value["found"], False)
                self.assertIn("rollout", str(value["diagnostics"]).lower())

    def test_rejects_a_rollout_content_changed_between_hash_and_read(self) -> None:
        original = self._payload(complete_rollout())
        replacement_records = complete_rollout()
        replacement_records[1]["payload"] = {
            "model": "swapped-model",
            "effort": "medium",
            "sandbox_policy": {"type": "read-only"},
        }
        replacement = self._payload(replacement_records)

        result, value = self._read_rollout(original, swap_payload=replacement)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(value["found"], False)
        self.assertIn("changed", str(value["diagnostics"]).lower())

    def test_rejects_a_same_bytes_rollout_replaced_between_hash_and_read(self) -> None:
        payload = self._payload(complete_rollout())

        result, value = self._read_rollout(
            payload,
            swap_payload=payload,
            replace_file=True,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(value["found"], False)
        self.assertIn("identity", str(value["diagnostics"]).lower())


if __name__ == "__main__":
    unittest.main()
