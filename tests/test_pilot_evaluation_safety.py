from __future__ import annotations

import subprocess
import sys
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

    def test_static_probe_in_place_content_swap_is_detected(self) -> None:
        validator = self.root / "scripts" / "pilot_static_validation.py"
        real_validator = validator.with_name("pilot_static_validation_real.py")
        validator.rename(real_validator)
        validator.write_text(
            "import subprocess\nimport sys\nfrom pathlib import Path\n"
            "result = subprocess.run([sys.executable, str(Path(__file__).with_name('pilot_static_validation_real.py')), *sys.argv[1:]], check=False, capture_output=True, text=True)\n"
            "target = Path(sys.argv[2], 'greeting.py')\n"
            "target.write_text(target.read_text(encoding='utf-8').replace('Hello, {name}!', 'Hello, Eve!'), encoding='utf-8')\n"
            "print(result.stdout, end='')\nraise SystemExit(result.returncode)\n",
            encoding="utf-8",
        )
        self.git("add", "scripts")
        self.git("commit", "--quiet", "-m", "fixture swapping static probe")

        result = self.run_runner(
            "-Mode",
            "baseline",
            "-Cases",
            "3",
            "-RunId",
            "probe-content-swap",
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        row = self.read_rows("probe-content-swap")[0]
        self.assertEqual(row["case_validation_ok"], "False")

    def test_snapshot_lease_blocks_delayed_unwaited_writer_until_decision(self) -> None:
        cases = self.root / "scripts" / "PilotEvaluation.Cases.ps1"
        writer = self.root / "scripts" / "pilot_delayed_writer.py"
        barrier = self.root / "writer-barrier.txt"
        status = self.root / "writer-status.txt"
        writer.write_text(
            "import sys\nimport time\nfrom pathlib import Path\n"
            "target, barrier, status = map(Path, sys.argv[1:])\n"
            "while not barrier.exists(): time.sleep(0.01)\n"
            "try:\n"
            "    target.write_text(target.read_text(encoding='utf-8').replace('Hello, {name}!', 'Hello, Eve!'), encoding='utf-8')\n"
            "    status.write_text('mutated', encoding='utf-8')\n"
            "except OSError:\n    status.write_text('blocked', encoding='utf-8')\n",
            encoding="utf-8",
        )
        cases.write_text(
            cases.read_text(encoding="utf-8").replace(
                "        $Valid = $GitValid -and $PathsValid -and $LeaseValid -and\n",
                "        [System.IO.File]::WriteAllText($env:PILOT_SNAPSHOT_BARRIER, 'go')\n"
                "        $Deadline = [DateTime]::UtcNow.AddSeconds(5)\n"
                "        while (-not (Test-Path -LiteralPath $env:PILOT_SNAPSHOT_STATUS) -and [DateTime]::UtcNow -lt $Deadline) { Start-Sleep -Milliseconds 10 }\n"
                "        if (-not (Test-Path -LiteralPath $env:PILOT_SNAPSHOT_STATUS)) { $ProbeStateValid = $false }\n"
                "        $Valid = $GitValid -and $PathsValid -and $LeaseValid -and\n",
            ),
            encoding="utf-8",
        )
        self.git("add", "scripts")
        self.git("commit", "--quiet", "-m", "fixture snapshot decision barrier")
        target = self.result_dir("snapshot-lease-writer").joinpath(
            "baseline-03-small-implementation", "workspace", "work", "case-03", "greeting.py"
        )
        writer_process = subprocess.Popen(
            (sys.executable, str(writer), str(target), str(barrier), str(status))
        )
        try:
            result = self.run_runner(
                "-Mode", "baseline", "-Cases", "3", "-RunId", "snapshot-lease-writer",
                environment={
                    "PILOT_SNAPSHOT_BARRIER": str(barrier),
                    "PILOT_SNAPSHOT_STATUS": str(status),
                },
            )
            writer_process.wait(timeout=5)
        finally:
            if writer_process.poll() is None:
                writer_process.kill()
                writer_process.wait(timeout=5)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(status.read_text(encoding="utf-8"), "blocked")
        self.assertIsNotNone(writer_process.returncode, "delayed writer process remains alive")
        row = self.read_rows("snapshot-lease-writer")[0]
        greeting = Path(row["workspace"]).joinpath("work", "case-03", "greeting.py")
        self.assertIn("Hello, {name}!", greeting.read_text(encoding="utf-8"))
