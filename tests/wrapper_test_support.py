from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import TypedDict

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase, ROOT


ROLE_SESSION_HELPER = ROOT / "scripts" / "CodexOrchestration.Session.ps1"
ROUTE_CONTROLLER = ROOT / "scripts" / "Invoke-CodexOrchestration.ps1"
REVIEWER_SCHEMA = ROOT / "schemas" / "reviewer-output.schema.json"


class CapturedArguments(TypedDict):
    model: str
    reasoning_effort: str
    sandbox: str
    ignore_user_config: bool
    strict_config: bool
    color: str
    output_schema: str
    output_last_message: str
    environment: dict[str, bool]


class WrapperTestCase(PilotEvaluationTestCase):
    def setUp(self) -> None:
        super().setUp()
        # Session evidence must live outside the worker workspace in production.
        # Keep the normal wrapper fixture truthful so a passing test exercises
        # an external CODEX_HOME rather than an insecure in-workspace default.
        shutil.rmtree(self.codex_home)
        self.codex_home = self.root.parent / f"{self.root.name}-controller-sessions"
        self.codex_home.mkdir()
        self.addCleanup(shutil.rmtree, self.codex_home, ignore_errors=True)
        # Controller artifacts deliberately live beside, rather than inside, the
        # worker workspace.  Each test supplies a fresh child of this directory.
        self.artifact_parent = self.root.parent / f"{self.root.name}-controller-artifacts"
        self.artifact_parent.mkdir()
        self.addCleanup(shutil.rmtree, self.artifact_parent, ignore_errors=True)
        self._artifact_counter = 0
        if REVIEWER_SCHEMA.is_file():
            schema_dir = self.root / "schemas"
            schema_dir.mkdir(exist_ok=True)
            shutil.copy2(REVIEWER_SCHEMA, schema_dir / REVIEWER_SCHEMA.name)

    def artifact_path(self, *parts: str) -> Path:
        return self.artifact_parent.joinpath(*parts)

    def fresh_artifact_path(self, prefix: str) -> Path:
        self._artifact_counter += 1
        return self.artifact_path(f"{prefix}-{self._artifact_counter:02d}")

    def run_role_session(
        self,
        role: str = "runner",
        *,
        task_prompt: str = "Inspect the fixture.",
        upstream_context: str = "",
        output_directory: Path | None = None,
        output_schema: Path | None = None,
        environment: dict[str, str] | None = None,
        workspace: Path | None = None,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        output = output_directory or self.fresh_artifact_path("role-output")
        workspace_path = workspace or self.root
        task_path = self.root / "task-prompt.txt"
        upstream_path = self.root / "upstream-context.txt"
        task_path.write_text(task_prompt, encoding="utf-8")
        upstream_path.write_text(upstream_context, encoding="utf-8")
        harness = self.root / "invoke-role-session.ps1"
        harness.write_text(
            """[CmdletBinding()]
param(
    [string]$CommonPath,
    [string]$Workspace,
    [string]$Role,
    [string]$TaskPath,
    [string]$UpstreamPath,
    [string]$OutputDirectory,
    [string]$OutputSchema
)
$ErrorActionPreference = 'Stop'
. $CommonPath
$ProtectedNames = @(
    'CODEX_INTERNAL_ORIGINATOR_OVERRIDE',
    'CODEX_THREAD_ID',
    'CODEX_PERMISSION_PROFILE'
)
foreach ($Name in $ProtectedNames) {
    [Environment]::SetEnvironmentVariable($Name, "parent-$Name", 'Process')
}
$Arguments = @{
    Workspace = $Workspace
    Role = $Role
    TaskPrompt = Get-Content -Raw -Encoding UTF8 -LiteralPath $TaskPath
    UpstreamContext = Get-Content -Raw -Encoding UTF8 -LiteralPath $UpstreamPath
    OutputDirectory = $OutputDirectory
}
if (-not [string]::IsNullOrWhiteSpace($OutputSchema)) {
    $Arguments.OutputSchema = $OutputSchema
}
$global:OutputEncoding = New-Object System.Text.UnicodeEncoding($false, $false)
$OutputEncodingBefore = $global:OutputEncoding.WebName
$Result = Invoke-CodexRoleSession @Arguments
$OutputEncodingAfter = $global:OutputEncoding.WebName
$EnvironmentAfter = @{}
foreach ($Name in $ProtectedNames) {
    $EnvironmentAfter[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
}
[pscustomobject]@{
    result = $Result
    environment_after = $EnvironmentAfter
    output_encoding_before = $OutputEncodingBefore
    output_encoding_after = $OutputEncodingAfter
} | ConvertTo-Json -Depth 8 -Compress
""",
            encoding="utf-8",
        )
        command = (
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(harness),
            "-CommonPath",
            str(ROLE_SESSION_HELPER),
            "-Workspace",
            str(workspace_path),
            "-Role",
            role,
            "-TaskPath",
            str(task_path),
            "-UpstreamPath",
            str(upstream_path),
            "-OutputDirectory",
            str(output),
            "-OutputSchema",
            str(output_schema or ""),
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
            cwd=cwd,
        )

    def read_role_capture(self, output_directory: Path | None = None) -> CapturedArguments:
        output = output_directory or self.root / "work" / "role-output"
        arguments = json.loads(output.joinpath("captured-arguments.json").read_text(encoding="utf-8"))
        environment = json.loads(output.joinpath("captured-environment.json").read_text(encoding="utf-8"))
        arguments["environment"] = environment
        return arguments

    def run_route(
        self,
        route: tuple[str, ...],
        *,
        task_prompt: str = "Complete the requested task.",
        output_directory: Path | None = None,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        output = output_directory or self.fresh_artifact_path("route-output")
        command = (
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROUTE_CONTROLLER),
            "-Workspace",
            str(self.root),
            "-Route",
            ",".join(route),
            "-TaskPrompt",
            task_prompt,
            "-OutputDirectory",
            str(output),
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
