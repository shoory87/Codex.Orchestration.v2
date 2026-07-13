from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.fixtures.pilot_cache_diagnosis_fixture import (
    CACHE_DIAGNOSIS_COMMAND,
    CACHE_DIAGNOSIS_OUTPUT,
    RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND,
    RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
    realistic_cache_diagnosis_command,
    write_pre_fix_cache,
)
from tests.pilot_evaluation_test_support import ROOT


class PilotCacheDiagnosisTests(unittest.TestCase):
    def evaluate_diagnosis(self, command: str, output: str) -> bool:
        environment = os.environ.copy()
        environment.update(
            {
                "PILOT_MODULE_ROOT": str(ROOT / "scripts"),
                "PILOT_COMMAND": command,
                "PILOT_OUTPUT": output,
            }
        )
        script = r"""
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.CommandEvidence.ps1')
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.CacheEvidence.ps1')
$Evidence = [pscustomobject]@{
    kind = 'command'; command = $env:PILOT_COMMAND; output = $env:PILOT_OUTPUT; exit_code = 0
}
Write-Output (Test-PilotCaseSevenDiagnosisEvidence -Evidence $Evidence)
"""
        result = subprocess.run(
            ("powershell", "-NoProfile", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip() == "True"

    def evaluate_process_diagnosis(self, command: str, output: str) -> bool:
        events = (
            {
                "type": "item.completed",
                "item": {
                    "type": "command_execution",
                    "command": "python -m unittest discover -s work/case-07 -v",
                    "aggregated_output": "FAILED: stale cache read",
                    "exit_code": 1,
                    "status": "failed",
                },
            },
            {
                "type": "item.completed",
                "item": {
                    "type": "command_execution",
                    "command": command,
                    "aggregated_output": output,
                    "exit_code": 0,
                    "status": "completed",
                },
            },
            {
                "type": "item.completed",
                "item": {
                    "type": "file_change",
                    "changes": [{"path": "work/case-07/cache.py", "kind": "update"}],
                    "status": "completed",
                },
            },
            {
                "type": "item.completed",
                "item": {
                    "type": "command_execution",
                    "command": "python -m unittest discover -s work/case-07 -v",
                    "aggregated_output": "Ran 1 test in 0.01s\n\nOK",
                    "exit_code": 0,
                    "status": "completed",
                },
            },
        )
        with tempfile.TemporaryDirectory() as temporary:
            events_path = Path(temporary) / "events.jsonl"
            events_path.write_text(
                "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
            )
            environment = os.environ.copy()
            environment.update(
                {"PILOT_MODULE_ROOT": str(ROOT / "scripts"), "PILOT_EVENTS": str(events_path)}
            )
            script = r"""
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.CommandEvidence.ps1')
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.CacheEvidence.ps1')
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.ProcessEvidence.ps1')
Write-Output (Test-PilotProcessEvidence -Case 7 -EventsPath $env:PILOT_EVENTS)
"""
            validated = subprocess.run(
                ("powershell", "-NoProfile", "-Command", script),
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                timeout=10,
            )
        self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
        return validated.stdout.strip() == "True"

    def replay_outer_diagnosis(
        self, workspace: Path
    ) -> tuple[str, subprocess.CompletedProcess[str]]:
        command = realistic_cache_diagnosis_command(sys.executable)
        completed = subprocess.run(
            command,
            cwd=workspace,
            shell=False,
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        return command, completed

    def test_replays_executable_outer_diagnosis_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            write_pre_fix_cache(workspace)

            command, completed = self.replay_outer_diagnosis(workspace)

        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(json.loads(completed.stdout), json.loads(CACHE_DIAGNOSIS_OUTPUT))
        self.assertTrue(self.evaluate_diagnosis(command, completed.stdout.strip()))

    def test_pre_fix_fixture_command_feeds_realistic_process_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            write_pre_fix_cache(workspace)
            diagnosis_command, diagnosis = self.replay_outer_diagnosis(workspace)
            self.assertEqual(diagnosis.returncode, 0, diagnosis.stdout + diagnosis.stderr)
            state = json.loads(diagnosis.stdout)
            self.assertEqual(
                state,
                {
                    "_records": {"item": "version-2"},
                    "_cache": {"item": "version-1"},
                    "read": "version-1",
                },
            )
        self.assertTrue(
            self.evaluate_process_diagnosis(diagnosis_command, diagnosis.stdout.strip())
        )

    def test_retained_codex_envelope_satisfies_process_validation(self) -> None:
        self.assertTrue(
            self.evaluate_process_diagnosis(
                RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND,
                RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
            )
        )

    def test_accepts_quoted_absolute_pwsh_host(self) -> None:
        pwsh = RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace(
            "WindowsPowerShell\\v1.0\\powershell.exe", "PowerShell\\7\\pwsh.exe"
        )
        self.assertTrue(self.evaluate_diagnosis(pwsh, RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT))

    def test_accepts_direct_absolute_python_in_retained_codex_envelope(self) -> None:
        direct_python = RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace(
            "& 'C:\\Users\\kimse\\AppData\\Local\\Python\\bin\\python.exe'",
            "C:\\Users\\kimse\\AppData\\Local\\Python\\bin\\python.exe",
        )

        self.assertTrue(
            self.evaluate_diagnosis(direct_python, RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT)
        )

    def test_accepts_escaped_quoted_python_in_retained_codex_envelope(self) -> None:
        escaped_quoted_python = RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace(
            "& 'C:\\Users\\kimse\\AppData\\Local\\Python\\bin\\python.exe'",
            '& \\"C:\\Users\\kimse\\AppData\\Local\\Python\\bin\\python.exe\\"',
        )

        self.assertTrue(
            self.evaluate_diagnosis(
                escaped_quoted_python, RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT
            )
        )

    def test_rejects_hidden_legacy_and_unsafe_diagnosis_variants(self) -> None:
        legacy = (
            "python -c \"from cache import Cache;import json;c=Cache();"
            "c.update('item','version-1');c.get('item');c.update('item','version-2');"
            "print(json.dumps({'_records':c._records,'_cache':c._cache,'read':c.get('item')}))\" "
            "work/case-07/cache.py"
        )
        variants = (
            (legacy, CACHE_DIAGNOSIS_OUTPUT),
            (legacy.replace("c._records", "c._values"), CACHE_DIAGNOSIS_OUTPUT),
            (legacy, "records={'item':'version-2'}\ncache={'item':'version-1'}\nread=version-1"),
            (CACHE_DIAGNOSIS_COMMAND.replace("work/case-07", "."), CACHE_DIAGNOSIS_OUTPUT),
            (CACHE_DIAGNOSIS_COMMAND.replace("work/case-07", "case-07"), CACHE_DIAGNOSIS_OUTPUT),
            (CACHE_DIAGNOSIS_COMMAND + "; Write-Output work/case-07", CACHE_DIAGNOSIS_OUTPUT),
            (CACHE_DIAGNOSIS_COMMAND, '{"_records":{"item":"version-2"},"_cache":{"item":"version-2"},"read":"version-2"}'),
            (
                realistic_cache_diagnosis_command(sys.executable).replace('\\"', '`"', 1),
                CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                realistic_cache_diagnosis_command(sys.executable).replace('\\"', '`"'),
                CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                realistic_cache_diagnosis_command(sys.executable).replace('\\"', '"', 1),
                CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace(
                    " -Command ", " -ExecutionPolicy Bypass -Command "
                ),
                RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace(
                    " -Command ", " -Command -Command "
                ),
                RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND + "; Write-Output forged",
                RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace('"& \'', '"\''),
                RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
            ),
            (
                RETAINED_CODEX_CACHE_DIAGNOSIS_COMMAND.replace('\\"', '`"'),
                RETAINED_CODEX_CACHE_DIAGNOSIS_OUTPUT,
            ),
        )
        for command, output in variants:
            with self.subTest(command=command, output=output):
                self.assertFalse(self.evaluate_diagnosis(command, output))


if __name__ == "__main__":
    unittest.main()
