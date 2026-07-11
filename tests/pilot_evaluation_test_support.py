from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "Invoke-PilotEvaluation.ps1"
RUNNER_HELPERS = (
    ROOT / "scripts" / "PilotEvaluation.Common.ps1",
    ROOT / "scripts" / "PilotEvaluation.RouteValidation.ps1",
    ROOT / "scripts" / "PilotEvaluation.Cases.ps1",
    ROOT / "scripts" / "PilotEvaluation.ProcessEvidence.ps1",
    ROOT / "scripts" / "PilotEvaluation.CommandEvidence.ps1",
    ROOT / "scripts" / "PilotEvaluation.CacheEvidence.ps1",
    ROOT / "scripts" / "PilotEvaluation.Behavior.ps1",
)
WRAPPER_FILES = (
    ROOT / "scripts" / "CodexOrchestration.Common.ps1",
    ROOT / "scripts" / "CodexOrchestration.Session.ps1",
    ROOT / "scripts" / "CodexOrchestration.Route.ps1",
    ROOT / "scripts" / "Invoke-CodexOrchestration.ps1",
)
REVIEWER_SCHEMA = ROOT / "schemas" / "reviewer-output.schema.json"
STUB = ROOT / "tests" / "fixtures" / "codex_stub.py"
PROMPT_DIR = ROOT / "tests" / "pilot-prompts"
FIXTURE_DIR = ROOT / "tests" / "pilot-fixtures"
BOUNDARIES = tuple(
    json.loads(FIXTURE_DIR.joinpath("01-boundaries.json").read_text(encoding="utf-8"))
)
AGENTS = {
    "deep-reasoner": ("gpt-5.6-sol", "xhigh", "read-only"),
    "worker": ("gpt-5.6-terra", "medium", "workspace-write"),
    "runner": ("gpt-5.6-luna", "low", "read-only"),
    "reviewer": ("gpt-5.6-terra", "high", "read-only"),
}
DEVELOPER_INSTRUCTIONS = {
    "deep-reasoner": "근거와 추론을 분리하고 어려운 문제만 분석합니다.",
    "worker": "할당된 파일만 수정하고 관련 검증을 실행합니다.",
    "runner": "읽기 전용 검색과 결정적 요약만 수행합니다.",
    "reviewer": "실제 변경과 검증 근거를 독립적으로 검토합니다.",
}


class PilotEvaluationTestCase(unittest.TestCase):
    root: Path
    bin_dir: Path
    codex_home: Path

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "scripts").mkdir()
        shutil.copytree(PROMPT_DIR, self.root / "tests" / "pilot-prompts")
        shutil.copytree(FIXTURE_DIR, self.root / "tests" / "pilot-fixtures")
        (self.root / ".codex" / "agents").mkdir(parents=True)
        (self.root / ".agents" / "skills" / "codex-orchestrator").mkdir(parents=True)
        shutil.copy2(RUNNER, self.root / "scripts" / RUNNER.name)
        for runner_helper in RUNNER_HELPERS:
            shutil.copy2(runner_helper, self.root / "scripts" / runner_helper.name)
        for wrapper_file in WRAPPER_FILES:
            shutil.copy2(wrapper_file, self.root / "scripts" / wrapper_file.name)
        (self.root / "schemas").mkdir()
        shutil.copy2(REVIEWER_SCHEMA, self.root / "schemas" / REVIEWER_SCHEMA.name)
        (self.root / "scripts" / "validate_orchestration.py").write_text(
            "raise SystemExit(0)\n",
            encoding="utf-8",
        )
        self.write_readme(BOUNDARIES)
        self.write_agent_configs()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.bin_dir.joinpath("codex.cmd").write_text(
            f'@"{sys.executable}" "{STUB}" %*\n',
            encoding="utf-8",
        )
        self.codex_home = self.root / "codex-home"
        self.codex_home.mkdir()
        self.root.joinpath(".gitignore").write_text(
            "bin/\ncodex-home/\nwork/\n__pycache__/\n",
            encoding="utf-8",
        )
        self.git("init", "--quiet")
        self.git("config", "user.email", "pilot@example.invalid")
        self.git("config", "user.name", "Pilot Tests")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "fixture")
        self.root.joinpath("HISTORY.md").write_text("second fixture commit\n", encoding="utf-8")
        self.git("add", "HISTORY.md")
        self.git("commit", "--quiet", "-m", "fixture history")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def git(self, *arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ("git", "-C", str(cwd or self.root), *arguments),
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )

    def write_agent_configs(self) -> None:
        for role, (model, effort, sandbox) in AGENTS.items():
            self.root.joinpath(".codex", "agents", f"{role}.toml").write_text(
                f'name = "{role}"\n'
                f'description = "Fixture contract for {role}."\n'
                f'model = "{model}"\n'
                f'model_reasoning_effort = "{effort}"\n'
                f'sandbox_mode = "{sandbox}"\n'
                'developer_instructions = """\n'
                f'{DEVELOPER_INSTRUCTIONS[role]}\n'
                '"""\n',
                encoding="utf-8",
            )

    def write_readme(self, boundaries: tuple[str, ...]) -> None:
        self.root.joinpath("README.md").write_text(
            "# Pilot\n\n## Pilot boundaries\n\n"
            + "".join(f"- {boundary}\n" for boundary in boundaries),
            encoding="utf-8",
        )

    def replace_wrapper_with_summary_fault(self, fault: str) -> None:
        wrapper = self.root / "scripts" / "Invoke-CodexOrchestration.ps1"
        real_wrapper = wrapper.with_name("Invoke-CodexOrchestration.Real.ps1")
        wrapper.rename(real_wrapper)
        fault_command = {
            "missing": "Remove-Item -LiteralPath (Join-Path $OutputDirectory 'route-summary.json') -Force",
            "malformed": "Set-Content -Encoding UTF8 -LiteralPath (Join-Path $OutputDirectory 'route-summary.json') -Value '{'",
        }[fault]
        wrapper.write_text(
            "[CmdletBinding()]\n"
            "param(\n"
            "    [Parameter(Mandatory = $true)][string]$Workspace,\n"
            "    [Parameter(Mandatory = $true)][string]$Route,\n"
            "    [Parameter(Mandatory = $true)][string]$TaskPrompt,\n"
            "    [Parameter(Mandatory = $true)][string]$OutputDirectory\n"
            ")\n"
            "$ErrorActionPreference = 'Stop'\n"
            "& (Join-Path $PSScriptRoot 'Invoke-CodexOrchestration.Real.ps1') @PSBoundParameters | Out-Null\n"
            f"{fault_command}\n",
            encoding="utf-8",
        )
        self.git("add", "scripts")
        self.git("commit", "--quiet", "-m", f"fixture {fault} wrapper summary")

    def replace_wrapper_with_artifact_faults(self) -> None:
        wrapper = self.root / "scripts" / "Invoke-CodexOrchestration.ps1"
        real_wrapper = wrapper.with_name("Invoke-CodexOrchestration.Real.ps1")
        wrapper.rename(real_wrapper)
        wrapper.write_text(
            """[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Workspace,
    [Parameter(Mandatory = $true)][string]$Route,
    [Parameter(Mandatory = $true)][string]$TaskPrompt,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'Invoke-CodexOrchestration.Real.ps1') @PSBoundParameters | Out-Null
$Fault = [Environment]::GetEnvironmentVariable('PILOT_STUB_ARTIFACT_FAULT', 'Process')
if ([string]::IsNullOrWhiteSpace($Fault)) { return }
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$SummaryPath = Join-Path $OutputDirectory 'route-summary.json'
$DispatchPath = Join-Path $OutputDirectory 'dispatches.jsonl'
$Summary = Get-Content -Raw -Encoding UTF8 -LiteralPath $SummaryPath | ConvertFrom-Json
$Dispatches = @(Get-Content -Encoding UTF8 -LiteralPath $DispatchPath | ForEach-Object { $_ | ConvertFrom-Json })
switch ($Fault) {
    'summary-missing-field' { $Summary.PSObject.Properties.Remove('base_route') }
    'summary-wrong-type' { $Summary.success = 'true' }
    'summary-wrong-base-route' { $Summary.base_route = @('runner') }
    'summary-wrong-actual-route' { $Summary.actual_route = @('worker') }
    'summary-recovery-mismatch' { $Summary.recovery_count = 1 }
    'summary-wrong-artifact' { $Summary.final = Join-Path $OutputDirectory 'other-final.txt' }
    'dispatch-missing-field' { $Dispatches[0].PSObject.Properties.Remove('model') }
    'dispatch-wrong-type' { $Dispatches[0].exit_code = '0' }
    'dispatch-wrong-role' { $Dispatches[0].requested_role = 'runner' }
    'dispatch-wrong-order' { [array]::Reverse($Dispatches) }
    'dispatch-wrong-count' { $Dispatches = @($Dispatches | Select-Object -First ($Dispatches.Count - 1)) }
    'dispatch-wrong-tuple' { $Dispatches[0].model = 'wrong-model' }
    'dispatch-duplicate-thread' { $Dispatches[1].thread_id = $Dispatches[0].thread_id }
    'dispatch-invalid-timestamp' { $Dispatches[0].started_at = 'not-a-timestamp' }
    'dispatch-overlap' {
        $Dispatches[1].started_at = '2000-01-01T00:00:00Z'
        $Dispatches[1].completed_at = '2000-01-01T00:00:01Z'
    }
    'dispatch-wrong-completion' { $Dispatches[0].completion = 'turn_aborted' }
    'dispatch-wrong-exit' { $Dispatches[0].exit_code = 7 }
    'dispatch-blank-rollout' { $Dispatches[0].source_rollout = '' }
    'dispatch-missing-rollout' { $Dispatches[0].source_rollout = Join-Path $OutputDirectory 'missing.jsonl' }
    default { throw "Unsupported artifact fault: $Fault" }
}
$SummaryJson = $Summary | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($SummaryPath, $SummaryJson + [Environment]::NewLine, $Utf8NoBom)
$DispatchJson = @($Dispatches | ForEach-Object { $_ | ConvertTo-Json -Depth 4 -Compress }) -join [Environment]::NewLine
[System.IO.File]::WriteAllText($DispatchPath, $DispatchJson + [Environment]::NewLine, $Utf8NoBom)
""",
            encoding="utf-8",
        )
        self.git("add", "scripts")
        self.git("commit", "--quiet", "-m", "fixture artifact faults")

    def run_runner(
        self,
        *arguments: str,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        command = (
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.root / "scripts" / RUNNER.name),
            *arguments,
        )
        process_environment = os.environ.copy()
        process_environment["PATH"] = str(self.bin_dir) + os.pathsep + process_environment["PATH"]
        process_environment["CODEX_HOME"] = str(self.codex_home)
        if environment is not None:
            process_environment.update(environment)
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=process_environment,
        )

    def result_dir(self, run_id: str) -> Path:
        return self.root / "work" / "pilot-results" / run_id

    def read_rows(self, run_id: str) -> list[dict[str, str]]:
        with self.result_dir(run_id).joinpath("summary.csv").open(
            encoding="utf-8-sig",
            newline="",
        ) as handle:
            return list(csv.DictReader(handle))
