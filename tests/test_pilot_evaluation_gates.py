from __future__ import annotations

import json
import os
import csv
import hashlib
import shutil
import subprocess
from pathlib import Path

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase


class PilotEvaluationGateTests(PilotEvaluationTestCase):
    def directory_link_or_skip(self, link: Path, target: Path) -> None:
        try:
            link.symlink_to(target, target_is_directory=True)
            return
        except OSError:
            pass
        environment = os.environ.copy()
        environment["PILOT_WORK_LINK"] = str(link)
        environment["PILOT_WORK_TARGET"] = str(target)
        junction = subprocess.run(
            (
                "powershell",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path $env:PILOT_WORK_LINK "
                "-Target $env:PILOT_WORK_TARGET -ErrorAction Stop | Out-Null",
            ),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        if junction.returncode != 0:
            self.skipTest(f"directory links are unavailable: {junction.stderr.strip()}")

    def preflight_acceptance_path(self, run_id: str) -> Path:
        return self.root / "work" / "pilot-preflight-results" / run_id / "acceptance.json"

    def assert_preflight_failure_artifact(
        self, run_id: str, reason: str, *, normal_run_roots_absent: bool = True
    ) -> None:
        acceptance_path = self.preflight_acceptance_path(run_id)
        self.assertTrue(acceptance_path.is_file())
        acceptance = json.loads(acceptance_path.read_text(encoding="utf-8-sig"))
        self.assertEqual(acceptance["schema_version"], 2)
        self.assertEqual(acceptance["status"], "failed")
        self.assertEqual(acceptance["stage"], "pre-dispatch")
        self.assertIn(reason, "\n".join(acceptance["errors"]))
        if normal_run_roots_absent:
            self.assertFalse(self.result_dir(run_id).exists())
            self.assertFalse(self.workspace_run_dir(run_id).exists())

    def write_passing_smoke_artifact(self, commit_sha: str, run_id: str = "known-smoke") -> Path:
        fixture_root = self.result_dir(run_id)
        fixture_root.mkdir(parents=True)
        profile_name = "default"
        profile_tuples = [
            {"role": "deep-reasoner", "model": "gpt-5.6-sol", "reasoning_effort": "xhigh"},
            {"role": "worker", "model": "gpt-5.6-terra", "reasoning_effort": "medium"},
            {"role": "runner", "model": "gpt-5.6-luna", "reasoning_effort": "low"},
            {"role": "reviewer", "model": "gpt-5.6-terra", "reasoning_effort": "high"},
        ]
        profile_hash = hashlib.sha256(
            "\n".join(
                [f"name={profile_name}"]
                + [
                    f"role={entry['role']};model={entry['model']};reasoning_effort={entry['reasoning_effort']}"
                    for entry in profile_tuples
                ]
            ).encode("utf-8")
        ).hexdigest()
        profile_tuples_json = json.dumps(profile_tuples, separators=(",", ":"))
        rows: list[dict[str, str]] = []
        for case, name in ((1, "01-query"), (3, "03-small-implementation"), (7, "07-root-cause")):
            baseline_telemetry = fixture_root / f"baseline-{case}.jsonl"
            baseline_telemetry.write_text("", encoding="utf-8")
            orchestrated_telemetry = fixture_root / f"orchestrated-{case}.jsonl"
            orchestrated_telemetry.write_text('{"model":"gpt-5.6-terra"}\n', encoding="utf-8")
            for mode, elapsed_seconds, telemetry in (
                ("baseline", "10", baseline_telemetry),
                ("orchestrated", "12.5", orchestrated_telemetry),
            ):
                rows.append(
                    {
                        "mode": mode,
                        "case": name,
                        "exit_code": "0",
                        "elapsed_seconds": elapsed_seconds,
                        "event_validation_ok": "True",
                        "final_validation_ok": "True",
                        "telemetry_validation_ok": "True",
                        "case_validation_ok": "True",
                        "recovery_count": "0",
                        "telemetry": str(telemetry),
                        "orchestrated_profile_name": profile_name if mode == "orchestrated" else "",
                        "orchestrated_profile_sha256": profile_hash if mode == "orchestrated" else "",
                        "orchestrated_profile_tuples": profile_tuples_json if mode == "orchestrated" else "",
                        "baseline_model": "gpt-5.6-sol" if mode == "baseline" else "",
                        "baseline_reasoning_effort": "high" if mode == "baseline" else "",
                        "baseline_sandbox": "workspace-write" if mode == "baseline" else "",
                        "baseline_profile_override": "False" if mode == "baseline" else "",
                    }
                )
        summary = fixture_root / "summary.csv"
        with summary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        acceptance = fixture_root / "acceptance.json"
        script = r"""
$ErrorActionPreference = 'Stop'
. (Join-Path $env:PILOT_PROFILE_ROOT 'scripts\PilotEvaluation.SafeIO.ps1')
. (Join-Path $env:PILOT_PROFILE_ROOT 'scripts\PilotEvaluation.Profiles.ps1')
. $env:PILOT_ACCEPTANCE_MODULE
$Rows = @(Import-Csv -Encoding UTF8 -LiteralPath $env:PILOT_SMOKE_SUMMARY)
$Result = Invoke-PilotAcceptance `
    -Rows $Rows `
    -Gate 'smoke' `
    -Mode 'all' `
    -Cases @(1, 3, 7) `
    -CommitSha $env:PILOT_COMMIT_SHA `
    -SummaryPath $env:PILOT_SMOKE_SUMMARY `
    -CloneSafetyOk $true `
    -ManifestSafetyOk $true `
    -ProfileRoot $env:PILOT_PROFILE_ROOT `
    -PilotResultsRoot (Join-Path $env:PILOT_PROFILE_ROOT 'work\pilot-results') `
    -ResolvedPilotRoleProfile (Resolve-PilotRoleProfile -Root $env:PILOT_PROFILE_ROOT -RoleProfile 'default')
if ($Result.status -cne 'passed') { throw ($Result.errors -join '; ') }
Write-PilotAcceptanceArtifact -Result $Result -Path $env:PILOT_SMOKE_ACCEPTANCE
"""
        environment = os.environ.copy()
        environment.update(
            {
                "PILOT_ACCEPTANCE_MODULE": str(self.root / "scripts" / "PilotEvaluation.Acceptance.ps1"),
                "PILOT_SMOKE_SUMMARY": str(summary),
                "PILOT_SMOKE_ACCEPTANCE": str(acceptance),
                "PILOT_COMMIT_SHA": commit_sha,
                "PILOT_PROFILE_ROOT": str(self.root),
            }
        )
        result = subprocess.run(
            ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return acceptance

    def test_full_preflight_accepts_only_a_controller_owned_smoke_run_id(self) -> None:
        commit_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.write_passing_smoke_artifact(commit_sha)
        script = r'''
$ErrorActionPreference = 'Stop'
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.SafeIO.ps1')
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.Profiles.ps1')
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.Acceptance.ps1')
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.Execution.ps1')
$profile = Resolve-PilotRoleProfile -Root $env:PILOT_GATE_ROOT -RoleProfile 'default'
Assert-PilotPreDispatchGate `
    -Gate full `
    -Mode all `
    -Cases @(1..8) `
    -CommitSha $env:PILOT_GATE_SHA `
    -ProfileRoot $env:PILOT_GATE_ROOT `
    -PilotResultsRoot (Join-Path $env:PILOT_GATE_ROOT 'work\pilot-results') `
    -SmokeRunId known-smoke `
    -ResolvedPilotRoleProfile $profile
'''
        environment = os.environ.copy()
        environment.update(
            {
                "PILOT_GATE_ROOT": str(self.root),
                "PILOT_GATE_SHA": commit_sha,
            }
        )
        result = subprocess.run(
            ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rejects_smoke_evidence_below_a_junction_work_ancestor(self) -> None:
        commit_sha = self.git("rev-parse", "HEAD").stdout.strip()
        self.write_passing_smoke_artifact(commit_sha)
        work = self.root / "work"
        target = self.root.parent / f"{self.root.name}-junction-work-target"
        self.addCleanup(shutil.rmtree, target, ignore_errors=True)
        shutil.move(str(work), str(target))
        self.directory_link_or_skip(work, target)
        script = r'''
$ErrorActionPreference = 'Stop'
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.SafeIO.ps1')
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.Profiles.ps1')
. (Join-Path $env:PILOT_GATE_ROOT 'scripts\PilotEvaluation.Acceptance.ps1')
$errors = [System.Collections.Generic.List[string]]::new()
$profile = Resolve-PilotRoleProfile -Root $env:PILOT_GATE_ROOT -RoleProfile 'default'
if (Test-PilotSmokeArtifact `
        -PilotResultsRoot (Join-Path $env:PILOT_GATE_ROOT 'work\pilot-results') `
        -SmokeRunId known-smoke `
        -CommitSha $env:PILOT_GATE_SHA `
        -ProfileRoot $env:PILOT_GATE_ROOT `
        -ResolvedPilotRoleProfile $profile `
        -Errors $errors) {
    throw 'junction ancestor smoke evidence was accepted'
}
'''
        environment = os.environ.copy()
        environment.update(
            {
                "PILOT_GATE_ROOT": str(self.root),
                "PILOT_GATE_SHA": commit_sha,
            }
        )
        result = subprocess.run(
            ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script),
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rejects_reused_run_artifacts_without_removing_them(self) -> None:
        stale = self.result_dir("stale") / "old"
        stale.mkdir(parents=True)
        stale.joinpath("marker.txt").write_text("stale", encoding="utf-8")

        result = self.run_runner("-Mode", "baseline", "-Cases", "1", "-RunId", "stale")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(stale.exists())
        self.assertEqual(stale.joinpath("marker.txt").read_text(encoding="utf-8"), "stale")
        self.assertIn(str(self.preflight_acceptance_path("stale")), result.stdout)
        self.assert_preflight_failure_artifact(
            "stale", "Pilot directory must be fresh and must not be reused", normal_run_roots_absent=False
        )

    def test_later_workspace_run_root_setup_failure_writes_evidence_without_dispatch(self) -> None:
        stale = self.workspace_run_dir("workspace-root-stale")
        stale.mkdir(parents=True)
        stale.joinpath("marker.txt").write_text("stale", encoding="utf-8")

        result = self.run_runner(
            "-Mode", "baseline", "-Cases", "1", "-RunId", "workspace-root-stale"
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(stale.exists())
        self.assertEqual(stale.joinpath("marker.txt").read_text(encoding="utf-8"), "stale")
        self.assertIn(str(self.preflight_acceptance_path("workspace-root-stale")), result.stdout)
        self.assert_preflight_failure_artifact(
            "workspace-root-stale", "Pilot directory must be fresh and must not be reused",
            normal_run_roots_absent=False,
        )
        self.assertTrue(self.result_dir("workspace-root-stale").is_dir())
        self.assertEqual(
            list(self.result_dir("workspace-root-stale").iterdir()),
            [],
            "setup failure must occur before any Codex dispatch artifacts are written",
        )

    def test_rejects_linked_artifact_root_before_dispatch(self) -> None:
        work = self.root / "work"
        work.mkdir()
        target = self.root / "linked-artifact-target"
        target.mkdir()
        artifact_root = work / "pilot-results"
        try:
            os.symlink(target, artifact_root, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"directory symlinks are unavailable: {error}")

        result = self.run_runner("-Mode", "baseline", "-Cases", "1", "-RunId", "linked-root")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe parent or reparse point", result.stderr)
        self.assertEqual(list(target.iterdir()), [])

    def test_rehomes_workspaces_as_siblings_of_controller_artifacts(self) -> None:
        result = self.run_runner(
            "-Mode", "all", "-Cases", "1", "-Gate", "none", "-RunId", "sibling-roots"
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        artifact_root = self.result_dir("sibling-roots")
        workspace_root = self.workspace_run_dir("sibling-roots")
        self.assertEqual(artifact_root.parent.parent, workspace_root.parent.parent)
        self.assertNotEqual(artifact_root, workspace_root)
        for row in self.read_rows("sibling-roots"):
            workspace = Path(row["workspace"])
            artifact_directory = Path(row["events"]).parent
            self.assertTrue(workspace.is_relative_to(workspace_root))
            self.assertTrue(artifact_directory.is_relative_to(artifact_root))
            self.assertFalse(workspace.is_relative_to(artifact_directory))
        acceptance = json.loads(artifact_root.joinpath("acceptance.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(acceptance["gate"], "none")
        self.assertEqual(acceptance["stage"], "post-dispatch")

    def test_full_gate_rejects_missing_smoke_before_dispatch(self) -> None:
        result = self.run_runner(
            "-Mode", "all", "-Cases", "1,2,3,4,5,6,7,8", "-Gate", "full", "-RunId", "full-missing-smoke",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("full gate requires a smoke acceptance artifact", result.stderr)
        self.assertIn(str(self.preflight_acceptance_path("full-missing-smoke")), result.stdout)
        self.assert_preflight_failure_artifact(
            "full-missing-smoke", "full gate requires a smoke acceptance artifact"
        )

    def test_full_gate_rejects_tampered_or_external_smoke_artifacts_before_dispatch(self) -> None:
        commit_sha = self.git("rev-parse", "HEAD").stdout.strip()
        tampered_smoke = self.write_passing_smoke_artifact(commit_sha, "tampered-smoke")
        tampered = json.loads(tampered_smoke.read_text(encoding="utf-8-sig"))
        tampered["input_summary"]["canonical_rows"] += "tampered"
        tampered["input_summary"]["canonical_sha256"] = "0" * 64
        tampered_smoke.write_text(json.dumps(tampered), encoding="utf-8")
        wrong_sha_smoke = self.write_passing_smoke_artifact(commit_sha, "different-sha-smoke")
        wrong_sha = json.loads(wrong_sha_smoke.read_text(encoding="utf-8-sig"))
        wrong_sha["commit_sha"] = "b" * 40
        wrong_sha_smoke.write_text(json.dumps(wrong_sha), encoding="utf-8")
        external_root = self.root.parent / f"{self.root.name}-external-smoke"
        external_root.mkdir()
        self.addCleanup(shutil.rmtree, external_root, ignore_errors=True)
        external_root.joinpath("acceptance.json").write_text("{}", encoding="utf-8")
        external_root.joinpath("summary.csv").write_text("run_id\nexternal\n", encoding="utf-8")

        for run_id in ("tampered-smoke", "different-sha-smoke", "external-smoke"):
            with self.subTest(run_id=run_id):
                result = self.run_runner(
                    "-Mode", "all", "-Cases", "1,2,3,4,5,6,7,8", "-Gate", "full",
                    "-SmokeRunId", run_id, "-RunId", f"full-{run_id}",
                )

                self.assertNotEqual(result.returncode, 0)
                self.assertIn(str(self.preflight_acceptance_path(f"full-{run_id}")), result.stdout)
                self.assert_preflight_failure_artifact(f"full-{run_id}", "smoke acceptance")
                self.assertEqual(tuple(self.root.rglob("captured-invocation.json")), ())

    def test_dirty_source_writes_pre_dispatch_evidence_without_dispatch(self) -> None:
        self.root.joinpath("dirty-before-evaluation.txt").write_text("dirty\n", encoding="utf-8")

        result = self.run_runner("-Mode", "baseline", "-Cases", "1", "-RunId", "dirty-source")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(self.preflight_acceptance_path("dirty-source")), result.stdout)
        self.assert_preflight_failure_artifact(
            "dirty-source", "Source worktree must be clean before pilot evaluation."
        )

    def test_smoke_gate_persists_acceptance_and_blocks_excess_latency(self) -> None:
        result = self.run_runner(
            "-Mode", "all", "-Cases", "1,3,7", "-Gate", "smoke", "-RunId", "smoke-latency",
            environment={"PILOT_STUB_ROLE_SESSION_DELAY_SECONDS": "1.2"},
        )

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        rows = self.read_rows("smoke-latency")
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(row["case_validation_ok"] == "True" for row in rows))
        acceptance = json.loads(
            self.result_dir("smoke-latency").joinpath("acceptance.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(acceptance["gate"], "smoke")
        self.assertEqual(acceptance["matrix"]["expected_rows"], 6)
        self.assertEqual(acceptance["status"], "failed")
        self.assertFalse(acceptance["metrics"]["median_latency"]["passed"])
        self.assertGreater(
            acceptance["metrics"]["median_latency"]["orchestrated_seconds"]
            - acceptance["metrics"]["median_latency"]["baseline_seconds"],
            1.0,
        )
