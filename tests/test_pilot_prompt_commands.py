from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.fixtures.pilot_case_stub import write_case_workspace
from tests.pilot_evaluation_test_support import ROOT


class PilotPromptCommandTests(unittest.TestCase):
    def test_prescribed_discover_commands_execute_repository_owned_fixtures(self) -> None:
        prompt_root = ROOT / "tests" / "pilot-prompts"
        for case in range(3, 9):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                workspace = Path(temporary)
                prompt = next(prompt_root.glob(f"{case:02d}-*.txt")).read_text(encoding="utf-8")
                write_case_workspace(prompt, workspace)
                result = subprocess.run(
                    (
                        sys.executable,
                        "-m",
                        "unittest",
                        "discover",
                        "-s",
                        f"work/case-{case:02d}",
                        "-v",
                    ),
                    cwd=workspace,
                    check=False,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                )
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertRegex(output, r"Ran [1-9]\d* tests? in ")
                self.assertIsNotNone(re.search(r"(?m)^OK$", output))


if __name__ == "__main__":
    unittest.main()
