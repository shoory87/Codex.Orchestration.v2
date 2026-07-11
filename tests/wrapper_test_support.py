from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import TypedDict

from tests.pilot_evaluation_test_support import PilotEvaluationTestCase, ROOT


ROLE_SESSION_HELPER = ROOT / "scripts" / "CodexOrchestration.Session.ps1"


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
    def run_role_session(
        self,
        role: str = "runner",
        *,
        task_prompt: str = "Inspect the fixture.",
        upstream_context: str = "",
        output_directory: Path | None = None,
        output_schema: Path | None = None,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        output = output_directory or self.root / "work" / "role-output"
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
            str(self.root),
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
        )

    def read_role_capture(self, output_directory: Path | None = None) -> CapturedArguments:
        output = output_directory or self.root / "work" / "role-output"
        arguments = json.loads(output.joinpath("captured-arguments.json").read_text(encoding="utf-8"))
        environment = json.loads(output.joinpath("captured-environment.json").read_text(encoding="utf-8"))
        arguments["environment"] = environment
        return arguments
