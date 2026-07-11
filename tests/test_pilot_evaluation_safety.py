from __future__ import annotations

import subprocess
import time
from pathlib import Path

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase


class PilotEvaluationSafetyTests(PilotEvaluationTestCase):
    def run_adversarial(self, fault: str, *, timeout: float = 8) -> tuple[int, float]:
        sentinel = self.root / f"{fault}-sentinel.txt"
        target = self.root / f"{fault}-target"
        target.mkdir()
        started = time.monotonic()
        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "3",
            "-RunId",
            f"adversarial-{fault}",
            environment={
                "PILOT_STUB_ADVERSARIAL": fault,
                "PILOT_ADVERSARIAL_SENTINEL": str(sentinel),
                "PILOT_ADVERSARIAL_TARGET": str(target),
            },
            timeout=timeout,
        )
        self.assertFalse(sentinel.exists())
        self.assertTrue(target.is_dir())
        return result.returncode, time.monotonic() - started

    def test_generated_source_import_write_is_never_executed(self) -> None:
        returncode, _ = self.run_adversarial("source-import-write")

        self.assertEqual(returncode, 1)

    def test_generated_test_import_write_is_never_executed(self) -> None:
        returncode, _ = self.run_adversarial("test-import-write")

        self.assertEqual(returncode, 1)

    def test_generated_infinite_loop_is_only_parsed(self) -> None:
        try:
            returncode, elapsed = self.run_adversarial("hang", timeout=4)
        except subprocess.TimeoutExpired as error:
            self.fail(f"generated code executed until timeout: {error}")

        self.assertEqual(returncode, 1)
        self.assertLess(elapsed, 4)

    def test_generated_network_call_is_never_executed(self) -> None:
        returncode, _ = self.run_adversarial("network")

        self.assertEqual(returncode, 1)

    def test_generated_destructive_call_is_never_executed(self) -> None:
        returncode, _ = self.run_adversarial("destructive")

        self.assertEqual(returncode, 1)

    def test_generated_syntax_error_fails_closed(self) -> None:
        returncode, _ = self.run_adversarial("syntax")

        self.assertEqual(returncode, 1)

    def test_generated_oversize_source_fails_closed(self) -> None:
        returncode, _ = self.run_adversarial("oversize")

        self.assertEqual(returncode, 1)

    def test_static_probe_write_is_detected_by_post_inventory(self) -> None:
        validator = self.root / "scripts" / "pilot_static_validation.py"
        validator.write_text(
            "from pathlib import Path\n"
            "import sys\n"
            "Path(sys.argv[2], 'probe-created.txt').write_text('created', encoding='utf-8')\n"
            "raise SystemExit(0)\n",
            encoding="utf-8",
        )
        self.git("add", "scripts/pilot_static_validation.py")
        self.git("commit", "--quiet", "-m", "fixture writing static probe")

        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "3",
            "-RunId",
            "probe-write",
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.read_rows("probe-write")[0]
        self.assertEqual(row["case_validation_ok"], "False")
        workspace = Path(row["workspace"])
        self.assertTrue(workspace.joinpath("work", "case-03", "probe-created.txt").is_file())
