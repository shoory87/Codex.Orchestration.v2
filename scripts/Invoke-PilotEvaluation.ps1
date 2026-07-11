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

function Get-OrchestratedRoute {
    param([int]$Case)
    if ($Case -in @(1, 2)) {
        return @('runner')
    }
    if ($Case -in @(3, 4, 5, 6)) {
        return @('worker', 'reviewer')
    }
    return @('deep-reasoner', 'worker', 'reviewer')
}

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
        $RouteSummaryPath = Join-Path $CaseDirectory 'route-summary.json'
        New-Item -ItemType File -Path $DiagnosticsPath | Out-Null
        $TaskPrompt = Get-Content -Raw -Encoding UTF8 -LiteralPath $PromptFile[0].FullName
        $RecoveryCount = 0
        $WrapperSuccess = $false
        $Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
        $PreviousErrorActionPreference = $ErrorActionPreference
        if ($CurrentMode -eq 'baseline') {
            $FullPrompt = "Do not spawn or use subagents. Complete this task directly as a single Sol agent.$Separator$Separator$TaskPrompt"
            $ExtraArgs = @('--sandbox', 'workspace-write', '--model', 'gpt-5.6-sol', '-c', 'model_reasoning_effort="high"')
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
            New-Item -ItemType File -Force -Path $TelemetryPath | Out-Null
        }
        else {
            $ExpectedRoute = @(Get-OrchestratedRoute -Case $Case)
            $WrapperPath = Join-Path $Workspace 'scripts\Invoke-CodexOrchestration.ps1'
            try {
                $ErrorActionPreference = 'Continue'
                & $WrapperPath `
                    -Workspace $Workspace `
                    -Route ($ExpectedRoute -join ',') `
                    -TaskPrompt $TaskPrompt `
                    -OutputDirectory $CaseDirectory 2> $RawDiagnosticsPath | Out-Null
                $WrapperExitCode = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $PreviousErrorActionPreference
            }
            $RouteSummaryValid = $false
            if (Test-Path -LiteralPath $RouteSummaryPath -PathType Leaf) {
                try {
                    $RouteSummary = Get-Content -Raw -Encoding UTF8 -LiteralPath $RouteSummaryPath |
                        ConvertFrom-Json -ErrorAction Stop
                    $ActualRoute = @($RouteSummary.base_route)
                    $RouteValid = $ActualRoute.Count -eq $ExpectedRoute.Count
                    if ($RouteValid) {
                        for ($Index = 0; $Index -lt $ExpectedRoute.Count; $Index++) {
                            if ($ActualRoute[$Index] -ne $ExpectedRoute[$Index]) {
                                $RouteValid = $false
                                break
                            }
                        }
                    }
                    $ArtifactsValid = $true
                    $ExpectedArtifacts = @{
                        events = $EventsPath
                        diagnostics = $DiagnosticsPath
                        final = $FinalPath
                        dispatches = $TelemetryPath
                        route_summary = $RouteSummaryPath
                    }
                    foreach ($Artifact in $ExpectedArtifacts.Keys) {
                        $ActualPath = [string]$RouteSummary.$Artifact
                        if (
                            [string]::IsNullOrWhiteSpace($ActualPath) -or
                            [System.IO.Path]::GetFullPath($ActualPath) -ne [System.IO.Path]::GetFullPath($ExpectedArtifacts[$Artifact])
                        ) {
                            $ArtifactsValid = $false
                        }
                    }
                    $RecoveryValid = [int]::TryParse([string]$RouteSummary.recovery_count, [ref]$RecoveryCount) -and
                        $RecoveryCount -in @(0, 1)
                    $RouteSummaryValid = $RouteValid -and $ArtifactsValid -and $RecoveryValid
                    $WrapperSuccess = $WrapperExitCode -eq 0 -and $RouteSummaryValid -and [bool]$RouteSummary.success
                }
                catch {
                    Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Wrapper route summary is invalid.'
                }
            }
            else {
                Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath -Value 'Wrapper route summary is missing.'
            }
            $ExitCode = if ($WrapperExitCode -ne 0) { $WrapperExitCode } elseif ($WrapperSuccess) { 0 } else { 1 }
        }
        $Stopwatch.Stop()
        if (Test-Path -LiteralPath $RawDiagnosticsPath) {
            Get-Content -LiteralPath $RawDiagnosticsPath | Add-Content -Encoding UTF8 -LiteralPath $DiagnosticsPath
            Remove-Item -LiteralPath $RawDiagnosticsPath -Force
        }
        foreach ($ArtifactPath in @($EventsPath, $FinalPath, $TelemetryPath)) {
            if (-not (Test-Path -LiteralPath $ArtifactPath -PathType Leaf)) {
                New-Item -ItemType File -Path $ArtifactPath | Out-Null
            }
        }
        $EventResult = Test-EventStream -EventsPath $EventsPath -DiagnosticsPath $DiagnosticsPath
        $FinalValid = Test-FinalResponse -FinalPath $FinalPath
        $TelemetryValid = $CurrentMode -eq 'baseline' -or
            ($WrapperSuccess -and (Get-Item -LiteralPath $TelemetryPath).Length -gt 0)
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
            recovery_count = $RecoveryCount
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
