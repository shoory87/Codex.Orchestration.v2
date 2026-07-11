[CmdletBinding()]
param(
    [ValidateSet('baseline', 'orchestrated', 'all')]
    [string]$Mode = 'all',
    [object]$Cases = (1..8),
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')]
    [string]$RunId = ''
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PromptDir = Join-Path $Root 'tests\pilot-prompts'
$FixtureDir = Join-Path $Root 'tests\pilot-fixtures'
$ResultRoot = Join-Path $Root 'work\pilot-results'
. (Join-Path $PSScriptRoot 'PilotEvaluation.Common.ps1')
. (Join-Path $PSScriptRoot 'PilotEvaluation.Telemetry.ps1')

$CaseNumbers = @(Get-CaseNumbers -Values $Cases)
if ($CaseNumbers -contains 1) {
    Assert-CaseOneBoundaries
}
if ([string]::IsNullOrWhiteSpace($RunId)) {
    $RunId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + ([guid]::NewGuid().ToString('N').Substring(0, 8))
}
$RunDirectory = Initialize-RunDirectory -Identifier $RunId
python (Join-Path $Root 'scripts\validate_orchestration.py') --root $Root --scope all
if ($LASTEXITCODE -ne 0) {
    throw 'Static orchestration contract validation failed.'
}
$FeatureLine = codex features list | Select-String '^multi_agent\s+stable\s+true$'
if (-not $FeatureLine) {
    throw 'Codex multi_agent must be stable and enabled.'
}

$CodexHome = [Environment]::GetEnvironmentVariable('CODEX_HOME')
if ([string]::IsNullOrWhiteSpace($CodexHome)) {
    $CodexHome = Join-Path $HOME '.codex'
}
$SessionRoot = Join-Path $CodexHome 'sessions'
$Modes = if ($Mode -eq 'all') { @('baseline', 'orchestrated') } else { @($Mode) }
$Rows = [System.Collections.Generic.List[object]]::new()
$HasFailures = $false
$Separator = [Environment]::NewLine

foreach ($CurrentMode in $Modes) {
    foreach ($Case in $CaseNumbers) {
        $CasePrefix = '{0:D2}-' -f $Case
        $PromptFile = @(Get-ChildItem -LiteralPath $PromptDir -Filter "$CasePrefix*.txt" -File)
        if ($PromptFile.Count -ne 1) {
            throw "Expected one prompt for case $Case, found $($PromptFile.Count)."
        }
        $CaseName = [System.IO.Path]::GetFileNameWithoutExtension($PromptFile[0].Name)
        $CaseDirectory = Join-Path $RunDirectory "$CurrentMode-$CaseName"
        New-Item -ItemType Directory -Path $CaseDirectory | Out-Null
        $Workspace = Join-Path $CaseDirectory 'workspace'
        New-IsolatedWorkspace -Destination $Workspace
        $EventsPath = Join-Path $CaseDirectory 'events.jsonl'
        $DiagnosticsPath = Join-Path $CaseDirectory 'diagnostics.log'
        $RawDiagnosticsPath = Join-Path $CaseDirectory 'diagnostics.raw'
        $FinalPath = Join-Path $CaseDirectory 'final.txt'
        $TelemetryPath = Join-Path $CaseDirectory 'dispatches.jsonl'
        New-Item -ItemType File -Path $DiagnosticsPath | Out-Null
        $TaskPrompt = Get-Content -Raw -Encoding UTF8 -LiteralPath $PromptFile[0].FullName
        if ($CurrentMode -eq 'baseline') {
            $FullPrompt = "Do not spawn or use subagents. Complete this task directly as a single Sol agent.$Separator$Separator$TaskPrompt"
            $ExtraArgs = @('--sandbox', 'workspace-write', '--model', 'gpt-5.6-sol', '-c', 'model_reasoning_effort="high"')
        }
        else {
            $FullPrompt = 'Use $codex-orchestrator for this task and follow it exactly.' + $Separator + $Separator + $TaskPrompt
            $ExtraArgs = @()
        }
        $SessionFilesBefore = @(Get-SessionFiles -SessionRoot $SessionRoot)
        $Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
        $PreviousErrorActionPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $FullPrompt |
                & codex exec --cd $Workspace --skip-git-repo-check --json --output-last-message $FinalPath @ExtraArgs '-' 2> $RawDiagnosticsPath |
                Set-Content -Encoding UTF8 -LiteralPath $EventsPath
            $ExitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $PreviousErrorActionPreference
        }
        $Stopwatch.Stop()
        if (Test-Path -LiteralPath $RawDiagnosticsPath) {
            Get-Content -LiteralPath $RawDiagnosticsPath |
                Set-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath
            Remove-Item -LiteralPath $RawDiagnosticsPath -Force
        }
        $EventResult = Test-EventStream -EventsPath $EventsPath -DiagnosticsPath $DiagnosticsPath
        $FinalValid = Test-FinalResponse -FinalPath $FinalPath
        $TelemetryValid = $true
        if ($CurrentMode -eq 'orchestrated') {
            $TelemetryValid = Export-ChildTelemetry -SessionRoot $SessionRoot -FilesBefore $SessionFilesBefore -ParentThreadId $EventResult.parent_thread_id -TelemetryPath $TelemetryPath -Case $Case
        }
        else {
            New-Item -ItemType File -Force -Path $TelemetryPath | Out-Null
        }
        $RowFailed = $ExitCode -ne 0 -or -not $EventResult.valid -or -not $FinalValid -or -not $TelemetryValid
        if ($RowFailed) {
            $HasFailures = $true
        }
        $Rows.Add([pscustomobject]@{
            run_id = $RunId
            mode = $CurrentMode
            case = $CaseName
            exit_code = $ExitCode
            elapsed_seconds = [math]::Round($Stopwatch.Elapsed.TotalSeconds, 2)
            event_validation_ok = [bool]$EventResult.valid
            final_validation_ok = [bool]$FinalValid
            telemetry_validation_ok = [bool]$TelemetryValid
            events = $EventsPath
            diagnostics = $DiagnosticsPath
            final = $FinalPath
            telemetry = $TelemetryPath
            workspace = $Workspace
        })
    }
}

$SummaryPath = Join-Path $RunDirectory 'summary.csv'
$Rows | Export-Csv -NoTypeInformation -Encoding UTF8 -LiteralPath $SummaryPath
Write-Host "Pilot results: $SummaryPath"
if ($HasFailures) {
    exit 1
}
