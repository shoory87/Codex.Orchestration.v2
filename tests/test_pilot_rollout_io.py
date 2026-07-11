from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PilotRolloutIoTests(unittest.TestCase):
    def test_rejects_file_swapped_between_check_and_locked_open(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            session_root = Path(temporary) / "sessions"
            session_root.mkdir()
            rollout = session_root / "rollout-thread.jsonl"
            swap = session_root / "swap.jsonl"
            started = "2026-07-11T00:00:00Z"
            completed = "2026-07-11T00:00:01Z"
            records = [
                {
                    "timestamp": started,
                    "type": "session_meta",
                    "payload": {
                        "id": "thread",
                        "session_id": "thread",
                        "timestamp": started,
                        "is_ephemeral": False,
                    },
                },
                {
                    "timestamp": started,
                    "type": "turn_context",
                    "payload": {
                        "model": "model",
                        "effort": "high",
                        "sandbox_policy": {"type": "read-only"},
                    },
                },
                {
                    "timestamp": completed,
                    "type": "event_msg",
                    "payload": {"type": "task_complete"},
                },
            ]
            rollout.write_text(
                "".join(json.dumps(record) + "\n" for record in records),
                encoding="utf-8",
            )
            swap.write_text(
                "".join(json.dumps(record) + "\n" for record in records)
                + json.dumps(
                    {
                        "timestamp": completed,
                        "type": "event_msg",
                        "payload": {"type": "note"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            environment = os.environ.copy()
            environment.update(
                {
                    "PILOT_MODULE_ROOT": str(ROOT / "scripts"),
                    "PILOT_TEST_ROOT": str(session_root),
                    "PILOT_TEST_PATH": str(rollout),
                    "PILOT_TEST_SWAP": str(swap),
                }
            )
            script = r"""
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.SafeIO.ps1')
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.RolloutIO.ps1')
$script:OriginalOpen = ${function:Open-PilotLockedFile}
$script:OpenCount = 0
function Open-PilotLockedFile {
    param([string]$Path)
    $script:OpenCount++
    if ($script:OpenCount -eq 2) {
        Move-Item -LiteralPath $Path -Destination ($Path + '.original')
        Move-Item -LiteralPath $env:PILOT_TEST_SWAP -Destination $Path
    }
    return & $script:OriginalOpen -Path $Path
}
$Dispatch = [pscustomobject]@{
    thread_id = 'thread'; model = 'model'; reasoning_effort = 'high'; sandbox = 'read-only'
    started_at = '2026-07-11T00:00:00Z'; completed_at = '2026-07-11T00:00:01Z'
}
$Result = Read-PilotRolloutEvidence -Path $env:PILOT_TEST_PATH -SessionRoot $env:PILOT_TEST_ROOT -Dispatch $Dispatch
if ($Result.valid) { exit 1 }
Write-Output $Result.error
"""

            result = subprocess.run(
                ("powershell", "-NoProfile", "-Command", script),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
            )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("changed during validation", result.stdout)


if __name__ == "__main__":
    unittest.main()
