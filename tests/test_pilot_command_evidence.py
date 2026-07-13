from __future__ import annotations

import os
import subprocess
import unittest
from dataclasses import dataclass

from tests.pilot_evaluation_test_support import ROOT


@dataclass(frozen=True, slots=True)
class EvidenceCase:
    command: str
    output: str


class PilotCommandEvidenceTests(unittest.TestCase):
    def evaluate(self, case: EvidenceCase) -> bool:
        environment = os.environ.copy()
        environment.update({"PILOT_COMMAND": case.command, "PILOT_OUTPUT": case.output})
        script = r"""
. (Join-Path $env:PILOT_MODULE_ROOT 'PilotEvaluation.CommandEvidence.ps1')
$Evidence = [pscustomobject]@{
    kind = 'command'; command = $env:PILOT_COMMAND; output = $env:PILOT_OUTPUT; exit_code = 0
}
Write-Output (Test-PilotGreenTestEvidence -Evidence $Evidence -Case 3)
"""
        environment["PILOT_MODULE_ROOT"] = str(ROOT / "scripts")
        result = subprocess.run(
            ("powershell", "-NoProfile", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip() == "True"

    def test_accepts_exact_single_runner_invocations(self) -> None:
        cases = (
            EvidenceCase(
                "python -m unittest work/case-03/test_greeting.py -v",
                "Ran 1 test in 0.01s\n\nOK",
            ),
            EvidenceCase(
                "& python -m unittest discover -s work/case-03 -v",
                "Ran 2 tests in 0.01s\n\nOK",
            ),
            EvidenceCase("pytest -q work/case-03/test_greeting.py", "1 passed in 0.01s"),
            EvidenceCase(
                "python -m pytest work/case-03/test_greeting.py -q",
                "1 passed in 0.01s",
            ),
            EvidenceCase(
                "powershell.exe -NoProfile -NonInteractive -Command \"& 'C:\\Python311\\python.exe' -m unittest discover -s work/case-03 -v\"",
                "Ran 1 test in 0.01s\n\nOK",
            ),
            EvidenceCase(
                '"C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command "& \'C:\\Python311\\python.exe\' -m unittest discover -s work/case-03 -v"',
                "Ran 1 test in 0.01s\n\nOK",
            ),
            EvidenceCase(
                '"C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command "C:\\Python311\\python.exe -m unittest discover -s work/case-03 -v"',
                "Ran 1 test in 0.01s\n\nOK",
            ),
            EvidenceCase(
                '"C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command "& \\"C:\\Python311\\python.exe\\" -m unittest discover -s work/case-03 -v"',
                "Ran 1 test in 0.01s\n\nOK",
            ),
        )
        for case in cases:
            with self.subTest(command=case.command):
                self.assertTrue(self.evaluate(case))

    def test_rejects_control_chaining_redirection_and_extra_targets(self) -> None:
        commands = (
            "python -m unittest discover -s work/case-99 -v; Write-Output work/case-03/test_greeting.py",
            "python -m unittest work/case-03/test_greeting.py | Write-Output OK",
            "python -m unittest work/case-03/test_greeting.py && Write-Output OK",
            "python -m unittest work/case-03/test_greeting.py || Write-Output OK",
            "python -m unittest work/case-03/test_greeting.py > result.txt",
            "python -m unittest work/case-03/test_greeting.py < result.txt",
            "python -m unittest work/case-03/test_greeting.py\nWrite-Output OK",
            "python -m unittest work/case-99/test_other.py work/case-03/test_greeting.py",
            "python -m unittest -v test_greeting.py",
            "python -m unittest -v .\\test_greeting.py",
            "python -m unittest discover -s . -v",
            "powershell -Command \"python -m unittest discover -s work/case-99 -v; Write-Output work/case-03/test_greeting.py\"",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assertFalse(self.evaluate(EvidenceCase(command, "Ran 1 test\nOK")))

    def test_rejects_failure_markers_and_runner_mismatched_summaries(self) -> None:
        cases = (
            EvidenceCase("python -m unittest work/case-03/test_greeting.py", "FAILED\nOK"),
            EvidenceCase("python -m unittest work/case-03/test_greeting.py", "Ran 1 test\nERROR\nOK"),
            EvidenceCase("python -m unittest work/case-03/test_greeting.py", "Ran 1 test\nTraceback\nOK"),
            EvidenceCase("python -m unittest work/case-03/test_greeting.py", "1 passed in 0.01s"),
            EvidenceCase("pytest work/case-03/test_greeting.py", "Ran 1 test\nOK"),
            EvidenceCase("pytest work/case-03/test_greeting.py", "1 passed, 1 failed in 0.01s"),
            EvidenceCase("pytest work/case-03/test_greeting.py", "1 passed, 2 errors in 0.01s"),
        )
        for case in cases:
            with self.subTest(output=case.output):
                self.assertFalse(self.evaluate(case))


if __name__ == "__main__":
    unittest.main()
