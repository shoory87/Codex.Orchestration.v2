from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.pilot_evaluation_test_support import ROOT


ACCEPTANCE_MODULE = ROOT / "scripts" / "PilotEvaluation.Acceptance.ps1"


class PilotAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def write_dispatches(self, name: str, delegated: bool = True) -> Path:
        path = self.root / f"{name}-dispatches.jsonl"
        model = "gpt-5.6-terra" if delegated else "gpt-5.6-sol"
        path.write_text(
            json.dumps({"requested_role": "worker", "model": model}) + "\n",
            encoding="utf-8",
        )
        return path

    def rows_for(
        self,
        cases: tuple[int, ...],
        *,
        baseline_seconds: float = 10.0,
        orchestrated_seconds: float = 12.5,
        delegated: bool = True,
    ) -> list[dict[str, str | int | float]]:
        rows: list[dict[str, str | int | float]] = []
        for case in cases:
            case_name = f"{case:02d}-case"
            rows.append(
                {
                    "mode": "baseline",
                    "case": case_name,
                    "exit_code": 0,
                    "elapsed_seconds": baseline_seconds,
                    "event_validation_ok": "True",
                    "final_validation_ok": "True",
                    "telemetry_validation_ok": "True",
                    "case_validation_ok": "True",
                    "recovery_count": 0,
                    "telemetry": "",
                }
            )
            rows.append(
                {
                    "mode": "orchestrated",
                    "case": case_name,
                    "exit_code": 0,
                    "elapsed_seconds": orchestrated_seconds,
                    "event_validation_ok": "True",
                    "final_validation_ok": "True",
                    "telemetry_validation_ok": "True",
                    "case_validation_ok": "True",
                    "recovery_count": 0,
                    "telemetry": str(self.write_dispatches(case_name, delegated)),
                }
            )
        return rows

    def invoke(
        self,
        rows: list[dict[str, str | int | float]],
        *,
        gate: str,
        cases: tuple[int, ...],
        commit_sha: str = "a" * 40,
        smoke_path: Path | None = None,
        stage: str = "post-dispatch",
        source_dirty_before: bool = False,
        source_dirty_after: bool = False,
        clone_safety_ok: bool = True,
        manifest_safety_ok: bool = True,
        additional_errors: tuple[str, ...] = (),
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, object], Path]:
        rows_path = self.root / "rows.json"
        result_path = self.root / f"{gate}-acceptance.json"
        summary_path = self.root / f"{gate}-summary.csv"
        rows_path.write_text(json.dumps(rows), encoding="utf-8")
        with summary_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        environment = os.environ.copy()
        environment.update(
            {
                "PILOT_ACCEPTANCE_MODULE": str(ACCEPTANCE_MODULE),
                "PILOT_ACCEPTANCE_ROWS": str(rows_path),
                "PILOT_ACCEPTANCE_RESULT": str(result_path),
                "PILOT_ACCEPTANCE_SUMMARY": str(summary_path),
                "PILOT_ACCEPTANCE_GATE": gate,
                "PILOT_ACCEPTANCE_CASES": ",".join(str(case) for case in cases),
                "PILOT_ACCEPTANCE_COMMIT": commit_sha,
                "PILOT_ACCEPTANCE_SMOKE": "" if smoke_path is None else str(smoke_path),
                "PILOT_ACCEPTANCE_STAGE": stage,
                "PILOT_ACCEPTANCE_SOURCE_DIRTY_BEFORE": str(source_dirty_before),
                "PILOT_ACCEPTANCE_SOURCE_DIRTY_AFTER": str(source_dirty_after),
                "PILOT_ACCEPTANCE_CLONE_SAFETY": str(clone_safety_ok),
                "PILOT_ACCEPTANCE_MANIFEST_SAFETY": str(manifest_safety_ok),
                "PILOT_ACCEPTANCE_ADDITIONAL_ERRORS": json.dumps(additional_errors),
            }
        )
        script = r'''
$ErrorActionPreference = 'Stop'
. $env:PILOT_ACCEPTANCE_MODULE
$decodedRows = Get-Content -Raw -Encoding UTF8 -LiteralPath $env:PILOT_ACCEPTANCE_ROWS | ConvertFrom-Json
$rows = @($decodedRows | ForEach-Object { $_ })
$cases = @($env:PILOT_ACCEPTANCE_CASES.Split(',') | ForEach-Object { [int]$_ })
$arguments = @{
    Rows = $rows
    Gate = $env:PILOT_ACCEPTANCE_GATE
    Mode = 'all'
    Cases = $cases
    Stage = $env:PILOT_ACCEPTANCE_STAGE
    CommitSha = $env:PILOT_ACCEPTANCE_COMMIT
    SummaryPath = $env:PILOT_ACCEPTANCE_SUMMARY
    SourceDirtyBefore = [System.Convert]::ToBoolean($env:PILOT_ACCEPTANCE_SOURCE_DIRTY_BEFORE)
    SourceDirtyAfter = [System.Convert]::ToBoolean($env:PILOT_ACCEPTANCE_SOURCE_DIRTY_AFTER)
    CloneSafetyOk = [System.Convert]::ToBoolean($env:PILOT_ACCEPTANCE_CLONE_SAFETY)
    ManifestSafetyOk = [System.Convert]::ToBoolean($env:PILOT_ACCEPTANCE_MANIFEST_SAFETY)
}
if (-not [string]::IsNullOrWhiteSpace($env:PILOT_ACCEPTANCE_SMOKE)) {
    $arguments.SmokeAcceptancePath = $env:PILOT_ACCEPTANCE_SMOKE
}
$additionalErrors = @(($env:PILOT_ACCEPTANCE_ADDITIONAL_ERRORS | ConvertFrom-Json))
if ($additionalErrors.Count -gt 0) {
    $arguments.AdditionalErrors = $additionalErrors
}
$result = Invoke-PilotAcceptance @arguments
Write-PilotAcceptanceArtifact -Result $result -Path $env:PILOT_ACCEPTANCE_RESULT
$result | ConvertTo-Json -Depth 16 -Compress
if ($result.status -eq 'passed') { exit 0 }
exit 1
'''
        result = subprocess.run(
            ("powershell", "-NoProfile", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        if not result.stdout.strip():
            self.fail(result.stderr)
        return result, json.loads(result.stdout), result_path

    def assert_failed(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_writes_complete_passing_smoke_artifact_at_exact_latency_threshold(self) -> None:
        rows = self.rows_for((1, 3, 7), orchestrated_seconds=12.5)

        result, artifact, artifact_path = self.invoke(rows, gate="smoke", cases=(1, 3, 7))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(artifact["schema_version"], 1)
        self.assertEqual(artifact["status"], "passed")
        self.assertEqual(artifact["stage"], "post-dispatch")
        self.assertEqual(artifact["matrix"], {"mode": "all", "cases": [1, 3, 7], "expected_rows": 6, "actual_rows": 6})
        self.assertEqual(artifact["source_dirty"], {"before": False, "after": False})
        self.assertEqual(artifact["metrics"]["median_latency"]["threshold_percent"], 25.0)
        self.assertTrue(artifact["metrics"]["median_latency"]["passed"])
        self.assertEqual(artifact["metrics"]["delegation"]["threshold_percent"], 70.0)
        self.assertTrue(artifact["metrics"]["delegation"]["passed"])
        self.assertEqual(len(artifact["input_summary"]["sha256"]), 64)
        self.assertEqual(artifact["input_summary"]["path"], str(self.root / "smoke-summary.csv"))
        self.assertEqual(artifact["input_summary"]["commit_sha"], "a" * 40)
        self.assertEqual(json.loads(artifact_path.read_text(encoding="utf-8-sig")), artifact)

    def test_rejects_latency_more_than_twenty_five_percent_above_baseline(self) -> None:
        rows = self.rows_for((1, 3, 7), orchestrated_seconds=12.51)

        result, artifact, artifact_path = self.invoke(rows, gate="smoke", cases=(1, 3, 7))

        self.assert_failed(result)
        self.assertEqual(artifact["status"], "failed")
        self.assertFalse(artifact["metrics"]["median_latency"]["passed"])
        self.assertTrue(artifact_path.is_file())

    def test_rejects_missing_or_duplicate_expected_rows(self) -> None:
        rows = self.rows_for((1, 3, 7))
        missing = rows[:-1]

        missing_result, missing_artifact, _ = self.invoke(missing, gate="smoke", cases=(1, 3, 7))
        duplicate_result, duplicate_artifact, _ = self.invoke(
            rows + [rows[-1]], gate="smoke", cases=(1, 3, 7)
        )

        self.assert_failed(missing_result)
        self.assertFalse(missing_artifact["metrics"]["row_completeness"]["passed"])
        self.assert_failed(duplicate_result)
        self.assertFalse(duplicate_artifact["metrics"]["row_completeness"]["passed"])

    def test_rejects_lower_orchestrated_success_rate(self) -> None:
        rows = self.rows_for((1, 3, 7))
        next(row for row in rows if row["mode"] == "orchestrated" and row["case"] == "03-case")[
            "case_validation_ok"
        ] = "False"

        result, artifact, _ = self.invoke(rows, gate="smoke", cases=(1, 3, 7))

        self.assert_failed(result)
        self.assertFalse(artifact["metrics"]["success_parity"]["passed"])

    def test_rejects_delegation_below_seventy_percent(self) -> None:
        rows = self.rows_for((1, 3, 7), delegated=False)

        result, artifact, _ = self.invoke(rows, gate="smoke", cases=(1, 3, 7))

        self.assert_failed(result)
        self.assertFalse(artifact["metrics"]["delegation"]["passed"])

    def test_rejects_invalid_duration_and_excess_recovery(self) -> None:
        duration_rows = self.rows_for((1, 3, 7))
        duration_rows[0]["elapsed_seconds"] = 0
        recovery_rows = self.rows_for((1, 3, 7))
        for row in recovery_rows:
            if row["mode"] == "orchestrated":
                row["recovery_count"] = 1

        duration_result, duration_artifact, _ = self.invoke(
            duration_rows, gate="smoke", cases=(1, 3, 7)
        )
        recovery_result, recovery_artifact, _ = self.invoke(
            recovery_rows, gate="smoke", cases=(1, 3, 7)
        )

        self.assert_failed(duration_result)
        self.assertFalse(duration_artifact["metrics"]["row_completeness"]["passed"])
        self.assert_failed(recovery_result)
        self.assertFalse(recovery_artifact["metrics"]["recovery"]["passed"])

    def test_rejects_dirty_source_snapshots(self) -> None:
        rows = self.rows_for((1, 3, 7))

        result, artifact, _ = self.invoke(
            rows,
            gate="smoke",
            cases=(1, 3, 7),
            source_dirty_before=True,
        )

        self.assert_failed(result)
        self.assertFalse(artifact["metrics"]["source_cleanliness"]["passed"])

    def test_rejects_invalid_current_commit_sha(self) -> None:
        rows = self.rows_for((1, 3, 7))

        result, artifact, _ = self.invoke(
            rows, gate="smoke", cases=(1, 3, 7), commit_sha="not-a-sha"
        )

        self.assert_failed(result)
        self.assertEqual(artifact["status"], "failed")
        self.assertIn("commit SHA", "\n".join(artifact["errors"]))

    def test_rejects_missing_observable_clone_or_manifest_safety_evidence(self) -> None:
        rows = self.rows_for((1, 3, 7))

        clone_result, clone_artifact, _ = self.invoke(
            rows, gate="smoke", cases=(1, 3, 7), clone_safety_ok=False
        )
        manifest_result, manifest_artifact, _ = self.invoke(
            rows, gate="smoke", cases=(1, 3, 7), manifest_safety_ok=False
        )

        self.assert_failed(clone_result)
        self.assertFalse(clone_artifact["metrics"]["clone_safety"]["passed"])
        self.assert_failed(manifest_result)
        self.assertFalse(manifest_artifact["metrics"]["manifest_safety"]["passed"])

    def test_full_requires_valid_same_commit_smoke_artifact(self) -> None:
        smoke_rows = self.rows_for((1, 3, 7))
        smoke_result, _, smoke_path = self.invoke(smoke_rows, gate="smoke", cases=(1, 3, 7))
        self.assertEqual(smoke_result.returncode, 0, smoke_result.stdout + smoke_result.stderr)
        full_rows = self.rows_for(tuple(range(1, 9)))

        result, artifact, _ = self.invoke(
            full_rows, gate="full", cases=tuple(range(1, 9)), smoke_path=smoke_path
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(artifact["smoke_prerequisite"]["passed"])

    def test_full_rejects_missing_mismatched_and_tampered_smoke_artifacts(self) -> None:
        full_rows = self.rows_for(tuple(range(1, 9)))
        missing_result, missing_artifact, _ = self.invoke(
            full_rows, gate="full", cases=tuple(range(1, 9))
        )
        smoke_rows = self.rows_for((1, 3, 7))
        smoke_result, _, smoke_path = self.invoke(smoke_rows, gate="smoke", cases=(1, 3, 7))
        self.assertEqual(smoke_result.returncode, 0, smoke_result.stdout + smoke_result.stderr)
        mismatch_result, mismatch_artifact, _ = self.invoke(
            full_rows,
            gate="full",
            cases=tuple(range(1, 9)),
            smoke_path=smoke_path,
            commit_sha="b" * 40,
        )
        tampered = json.loads(smoke_path.read_text(encoding="utf-8-sig"))
        tampered["input_summary"]["canonical_rows"] += "tampered"
        tampered["input_summary"]["canonical_sha256"] = hashlib.sha256(
            tampered["input_summary"]["canonical_rows"].encode("utf-8")
        ).hexdigest()
        tampered["input_summary"]["sha256"] = hashlib.sha256(b"rewritten-summary").hexdigest()
        smoke_path.write_text(json.dumps(tampered), encoding="utf-8")
        tampered_result, tampered_artifact, _ = self.invoke(
            full_rows, gate="full", cases=tuple(range(1, 9)), smoke_path=smoke_path
        )

        self.assert_failed(missing_result)
        self.assertFalse(missing_artifact["smoke_prerequisite"]["passed"])
        self.assert_failed(mismatch_result)
        self.assertFalse(mismatch_artifact["smoke_prerequisite"]["passed"])
        self.assert_failed(tampered_result)
        self.assertFalse(tampered_artifact["smoke_prerequisite"]["passed"])

    def test_full_rejects_pre_dispatch_or_invalid_sha_smoke_artifacts(self) -> None:
        smoke_rows = self.rows_for((1, 3, 7))
        smoke_result, _, smoke_path = self.invoke(smoke_rows, gate="smoke", cases=(1, 3, 7))
        self.assertEqual(smoke_result.returncode, 0, smoke_result.stdout + smoke_result.stderr)
        full_rows = self.rows_for(tuple(range(1, 9)))

        pre_dispatch = json.loads(smoke_path.read_text(encoding="utf-8-sig"))
        pre_dispatch["stage"] = "pre-dispatch"
        smoke_path.write_text(json.dumps(pre_dispatch), encoding="utf-8")
        pre_result, pre_artifact, _ = self.invoke(
            full_rows, gate="full", cases=tuple(range(1, 9)), smoke_path=smoke_path
        )
        self.assert_failed(pre_result)
        self.assertFalse(pre_artifact["smoke_prerequisite"]["passed"])

        invalid_sha = json.loads(smoke_path.read_text(encoding="utf-8"))
        invalid_sha["stage"] = "post-dispatch"
        invalid_sha["commit_sha"] = "invalid"
        smoke_path.write_text(json.dumps(invalid_sha), encoding="utf-8")
        sha_result, sha_artifact, _ = self.invoke(
            full_rows, gate="full", cases=tuple(range(1, 9)), smoke_path=smoke_path
        )
        self.assert_failed(sha_result)
        self.assertFalse(sha_artifact["smoke_prerequisite"]["passed"])

    def test_rejects_pre_dispatch_current_result(self) -> None:
        rows = self.rows_for((1, 3, 7))

        result, artifact, _ = self.invoke(
            rows, gate="smoke", cases=(1, 3, 7), stage="pre-dispatch"
        )

        self.assert_failed(result)
        self.assertEqual(artifact["stage"], "pre-dispatch")
        self.assertIn("post-dispatch", "\n".join(artifact["errors"]))

    def test_rejects_post_dispatch_result_when_controller_reports_failure(self) -> None:
        rows = self.rows_for((1, 3, 7))

        result, artifact, _ = self.invoke(
            rows,
            gate="smoke",
            cases=(1, 3, 7),
            additional_errors=("controller finalization failed",),
        )

        self.assert_failed(result)
        self.assertEqual(artifact["stage"], "post-dispatch")
        self.assertIn("controller finalization failed", artifact["errors"])

    def test_full_rejects_wrong_matrix_before_smoke(self) -> None:
        rows = self.rows_for((1, 3, 7))

        result, artifact, _ = self.invoke(rows, gate="full", cases=(1, 3, 7))

        self.assert_failed(result)
        self.assertFalse(artifact["metrics"]["matrix"]["passed"])


if __name__ == "__main__":
    unittest.main()
